"""Label and tasting photos: validate, normalize, store, and clean up files.

Every upload is decoded and re-encoded, so what's stored is always a plain
JPEG we produced: upright, at most MAX_EDGE px on the long side, no EXIF (GPS,
camera serials). Files are named by random UUID under DATA_DIR/uploads/.
"""

import io
import logging
import os
import re
import tempfile
import uuid
import warnings
from pathlib import Path
from typing import BinaryIO

from PIL import Image, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener
from sqlalchemy.orm import Session

from wine.exceptions import NotFoundError
from wine.models import TastingEvent, Wine
from wine.validation import ValidationError

log = logging.getLogger(__name__)

register_heif_opener()  # iPhone HEIC/HEIF uploads

MAX_UPLOAD_BYTES = 15 * 1024 * 1024
MAX_EDGE = 1600
MAX_PIXELS = 50_000_000  # refuse "decompression bombs" before decoding
JPEG_QUALITY = 85
ALLOWED_FORMATS = {"JPEG", "PNG", "HEIF", "WEBP"}

UPLOADS_SUBDIR = "uploads"
_FILENAME_RE = re.compile(r"^[0-9a-f]{32}\.jpg$")


def uploads_dir(data_dir: Path) -> Path:
    return Path(data_dir) / UPLOADS_SUBDIR


def is_photo_filename(name: str) -> bool:
    """Only names we generate are ever served — rules out traversal entirely."""
    return bool(_FILENAME_RE.fullmatch(name))


def photo_url(rel_path: str | None) -> str | None:
    if not rel_path:
        return None
    return f"/api/v1/photos/{Path(rel_path).name}"


def load_image(stream: BinaryIO) -> Image.Image:
    """Decode and validate an upload: upright RGB image, or ValidationError('photo')."""
    data = stream.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValidationError("photo", "must be 15 MB or smaller")
    if not data:
        raise ValidationError("photo", "is empty")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            img = Image.open(io.BytesIO(data))
            if img.format not in ALLOWED_FORMATS:
                raise ValidationError("photo", "must be a JPEG, PNG, HEIC or WebP image")
            if img.width * img.height > MAX_PIXELS:
                raise ValidationError("photo", "has too many pixels")
            img.load()
    except ValidationError:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombWarning, Image.DecompressionBombError):
        raise ValidationError("photo", "must be a JPEG, PNG, HEIC or WebP image") from None
    except (OSError, SyntaxError, ValueError):
        raise ValidationError("photo", "could not be read (file damaged?)") from None

    img = ImageOps.exif_transpose(img)  # apply camera rotation before EXIF is dropped
    if img.mode in ("RGBA", "LA", "P"):
        rgba = img.convert("RGBA")
        background = Image.new("RGB", rgba.size, "white")
        background.paste(rgba, mask=rgba.getchannel("A"))
        img = background
    elif img.mode != "RGB":
        img = img.convert("RGB")
    return img


def normalize_image(stream: BinaryIO) -> bytes:
    """Decode an upload and return a clean JPEG, or raise ValidationError('photo')."""
    img = load_image(stream)
    img.thumbnail((MAX_EDGE, MAX_EDGE), Image.Resampling.LANCZOS)  # only ever shrinks
    out = io.BytesIO()
    # No exif= argument: the saved file carries no metadata.
    img.save(out, "JPEG", quality=JPEG_QUALITY, optimize=True, progressive=True)
    return out.getvalue()


def save_photo(data_dir: Path, jpeg: bytes) -> str:
    """Write atomically (temp file + rename). Returns the path relative to data_dir."""
    folder = uploads_dir(data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.jpg"
    fd, tmp = tempfile.mkstemp(dir=folder, suffix=".part")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(jpeg)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, folder / name)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return f"{UPLOADS_SUBDIR}/{name}"


def delete_photo_file(data_dir: Path, rel_path: str | None) -> None:
    """Best effort: a leftover file is harmless, a failed request is not."""
    if not rel_path or not is_photo_filename(Path(rel_path).name):
        return
    try:
        (uploads_dir(data_dir) / Path(rel_path).name).unlink(missing_ok=True)
    except OSError:
        log.warning("Could not delete photo %s", rel_path, exc_info=True)


def _replace(session: Session, data_dir: Path, obj, attr: str, stream: BinaryIO | None) -> None:
    """Set (stream) or clear (None) obj.<attr>; old file removed only after commit."""
    new_path = save_photo(data_dir, normalize_image(stream)) if stream is not None else None
    old_path = getattr(obj, attr)
    setattr(obj, attr, new_path)
    try:
        session.commit()
    except BaseException:
        session.rollback()
        delete_photo_file(data_dir, new_path)
        raise
    if old_path != new_path:
        delete_photo_file(data_dir, old_path)


def set_label_photo(
    session: Session, data_dir: Path, wine_id: int, stream: BinaryIO | None
) -> Wine:
    wine = session.get(Wine, wine_id)
    if wine is None:
        raise NotFoundError("wine", wine_id)
    _replace(session, data_dir, wine, "label_photo_path", stream)
    return wine


def set_tasting_photo(
    session: Session, data_dir: Path, tasting_id: int, stream: BinaryIO | None
) -> TastingEvent:
    tasting = session.get(TastingEvent, tasting_id)
    if tasting is None:
        raise NotFoundError("tasting", tasting_id)
    _replace(session, data_dir, tasting, "photo_path", stream)
    return tasting
