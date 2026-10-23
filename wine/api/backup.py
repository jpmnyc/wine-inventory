import tempfile
import zipfile
from pathlib import Path

from flask import Blueprint, current_app, send_file

from wine.backup import copy_database, integrity_check, manifest_path
from wine.db import db_path
from wine.errors import APIError
from wine.maintenance import utcnow
from wine.services.photos import is_photo_filename, uploads_dir

bp = Blueprint("backup", __name__, url_prefix="/backup")


def build_backup_zip(data_dir: Path):
    """Fresh, integrity-checked DB copy + photos + manifest, as a temp file (seek 0).

    Returned open on purpose: send_file() closes it after the response is sent,
    which deletes it.
    """
    out = tempfile.TemporaryFile()  # noqa: SIM115
    try:
        _write_zip(data_dir, out)
    except BaseException:
        out.close()
        raise
    out.seek(0)
    return out


def _write_zip(data_dir: Path, out) -> None:
    with tempfile.TemporaryDirectory() as work:
        copy = Path(work) / "wine.db"
        copy_database(db_path(data_dir), copy)
        check = integrity_check(copy)
        if check != "ok":
            raise APIError(
                503,
                "backup_failed",
                "The database copy failed its integrity check.",
                {"check": check},
            )
        with zipfile.ZipFile(out, "w") as zf:
            zf.write(copy, "wine.db", compress_type=zipfile.ZIP_DEFLATED)
            manifest = manifest_path(data_dir)
            if manifest.exists():
                zf.write(manifest, "backups/manifest.json", compress_type=zipfile.ZIP_DEFLATED)
            photos = uploads_dir(data_dir)
            if photos.exists():
                for photo in sorted(photos.iterdir()):
                    if is_photo_filename(photo.name):
                        # JPEGs are already compressed; storing is faster and no bigger.
                        zf.write(photo, f"uploads/{photo.name}", compress_type=zipfile.ZIP_STORED)


@bp.get("/download")
def download():
    data_dir = current_app.config["DATA_DIR"]
    if not db_path(data_dir).exists():
        raise APIError(404, "not_found", "There is no database to back up yet.")
    archive = build_backup_zip(data_dir)
    response = send_file(
        archive,
        mimetype="application/zip",
        as_attachment=True,
        download_name=f"wine-backup-{utcnow():%Y%m%d-%H%M%S}.zip",
    )
    response.headers["Cache-Control"] = "no-store"
    return response
