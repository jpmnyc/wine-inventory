"""The Inbox: bottles captured on the phone, turned into a wine + lot later.

OCR runs the first time a capture is opened, not when it's taken: the phone
gets an instant save, and the slow part happens on the laptop where the text
is actually read. The result is cached on the capture.
"""

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from wine.db import fold
from wine.exceptions import NotFoundError
from wine.models import BottleLot, Capture, StorageUnit, Wine
from wine.services.barcode import gtin_variants, normalize_gtin
from wine.services.lots import build_lot
from wine.services.ocr import OCRUnavailable, read_label
from wine.services.photos import delete_photo_file, normalize_image, save_photo, uploads_dir
from wine.services.search import equals_folded
from wine.services.wines import BlendItem, build_wine, get_wine
from wine.validation import ValidationError

log = logging.getLogger(__name__)

EDITABLE_FIELDS = frozenset(
    {
        "quantity",
        "storage_unit_id",
        "rack_number",
        "producer",
        "wine_name",
        "vintage",
        "note",
        "barcode",
    }
)
MAX_MATCHES = 5


def _get(session: Session, capture_id: int) -> Capture:
    capture = session.get(Capture, capture_id)
    if capture is None:
        raise NotFoundError("capture", capture_id)
    return capture


def _apply(session: Session, capture: Capture, fields: dict[str, Any]) -> None:
    unknown = set(fields) - EDITABLE_FIELDS
    if unknown:
        raise ValidationError(sorted(unknown)[0], "is not an editable field")
    for name, value in fields.items():
        if name == "storage_unit_id":
            unit = None if value is None else session.get(StorageUnit, value)
            if value is not None and unit is None:
                raise ValidationError("storage_unit_id", "unknown storage unit")
            capture.storage_unit = unit
        elif name == "barcode":
            capture.barcode = None if value in (None, "") else normalize_gtin(value)
        else:
            setattr(capture, name, value)


def _commit(session: Session, new_photo: str | None, data_dir: Path) -> None:
    try:
        session.commit()
    except BaseException:
        session.rollback()
        delete_photo_file(data_dir, new_photo)
        raise


# --- create / read / update / delete -------------------------------------------------


def create_capture(
    session: Session, data_dir: Path, fields: dict[str, Any], photo: BinaryIO | None = None
) -> Capture:
    """Save a capture. Field errors are raised before the photo is written."""
    fields = {"quantity": 1, **fields}
    capture = Capture(quantity=fields.pop("quantity"))
    _apply(session, capture, fields)
    new_photo = save_photo(data_dir, normalize_image(photo)) if photo is not None else None
    capture.photo_path = new_photo
    # Added only now: the storage-unit lookup in _apply could otherwise autoflush
    # a half-built capture and trip its photo-or-producer check.
    session.add(capture)
    _commit(session, new_photo, data_dir)
    return capture


def list_captures(session: Session, limit: int, offset: int) -> tuple[list[Capture], int]:
    total = session.scalar(select(func.count()).select_from(Capture)) or 0
    items = session.scalars(
        select(Capture)
        .order_by(Capture.captured_at.desc(), Capture.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(items), total


def get_capture(session: Session, capture_id: int) -> Capture:
    return _get(session, capture_id)


def update_capture(session: Session, capture_id: int, fields: dict[str, Any]) -> Capture:
    capture = _get(session, capture_id)
    _apply(session, capture, fields)
    session.commit()
    return capture


def delete_capture(session: Session, data_dir: Path, capture_id: int) -> None:
    capture = _get(session, capture_id)
    photo = capture.photo_path
    session.delete(capture)
    session.commit()
    delete_photo_file(data_dir, photo)


def inbox_bottles(session: Session) -> int:
    return session.scalar(select(func.coalesce(func.sum(Capture.quantity), 0))) or 0


# --- OCR --------------------------------------------------------------------------------


def ensure_ocr(session: Session, data_dir: Path, capture: Capture) -> str:
    """Read the label once and cache it. Returns "done", "no_photo" or "unavailable"."""
    if capture.photo_path is None:
        return "no_photo"
    if capture.ocr_text is not None:
        return "done"
    path = uploads_dir(data_dir) / Path(capture.photo_path).name
    try:
        with path.open("rb") as f:
            result = read_label(f)
    except (OCRUnavailable, OSError, ValidationError) as exc:
        # Not cached: Tesseract may be back, or the photo restored, next time.
        log.warning("OCR failed for capture %s: %s", capture.id, exc)
        return "unavailable"
    capture.ocr_text = result.text
    capture.vintage_guess = result.vintage_guess
    session.commit()
    return "done"


# --- matching against the cellar ---------------------------------------------------------


@dataclass(frozen=True)
class Match:
    kind: str  # "same_wine" | "other_vintage"
    matched_on: str  # "barcode" | "name"
    wine: Wine


def _words_in(needle: str | None, text: str) -> bool:
    if not needle:
        return False
    return re.search(rf"(?<!\w){re.escape(fold(needle))}(?!\w)", text) is not None


def find_matches(session: Session, capture: Capture) -> list[Match]:
    """Wines this capture may be: same barcode, or same producer (and name) as typed or read.

    "same_wine" means the vintage agrees too (NV with NV), so the capture can
    simply become a new lot of that wine.
    """
    vintage = capture.vintage if capture.vintage is not None else capture.vintage_guess
    candidates: list[tuple[str, Wine]] = []

    if capture.barcode:
        by_code = session.scalars(
            select(Wine).where(Wine.barcode.in_(gtin_variants(capture.barcode)))
        )
        candidates += [("barcode", w) for w in by_code]

    if capture.producer:
        # Typed: producer must agree exactly; the name too, when one was typed.
        same_producer = session.scalars(
            select(Wine).where(equals_folded(Wine.producer, capture.producer))
        )
        candidates += [
            ("name", w)
            for w in same_producer
            if capture.wine_name is None or fold(w.wine_name or "") == fold(capture.wine_name)
        ]
    elif capture.ocr_text:
        # Read from the label: the producer (and name, if the wine has one) must
        # appear in the text as whole words.
        text = " ".join(fold(capture.ocr_text).split())
        candidates += [
            ("name", w)
            for w in session.scalars(select(Wine))
            if _words_in(w.producer, text) and (not w.wine_name or _words_in(w.wine_name, text))
        ]

    matches: dict[int, Match] = {}
    for matched_on, wine in candidates:
        if wine.id not in matches:  # barcode was added first, so it wins
            kind = "same_wine" if wine.vintage == vintage else "other_vintage"
            matches[wine.id] = Match(kind, matched_on, wine)
    ordered = sorted(
        matches.values(),
        key=lambda m: (
            m.kind != "same_wine",
            m.matched_on != "barcode",
            -(m.wine.vintage or 0),
            -m.wine.id,
        ),
    )
    return ordered[:MAX_MATCHES]


def bottles_by_wine(session: Session, wine_ids: Sequence[int]) -> dict[int, int]:
    rows = session.execute(
        select(BottleLot.wine_id, func.sum(BottleLot.quantity))
        .where(BottleLot.wine_id.in_(wine_ids))
        .group_by(BottleLot.wine_id)
    )
    return {wine_id: bottles for wine_id, bottles in rows}


# --- processing ---------------------------------------------------------------------------


def process_capture(
    session: Session,
    data_dir: Path,
    capture_id: int,
    *,
    wine_id: int | None = None,
    wine_fields: dict[str, Any] | None = None,
    blend: Sequence[BlendItem] | None = None,
    lot_fields: dict[str, Any] | None = None,
) -> tuple[Wine, BottleLot]:
    """Turn a capture into a lot of an existing wine (wine_id) or of a new one (wine_fields).

    One transaction: the wine, the lot, the label photo and the capture's
    removal all happen, or none do. Lot fields not given come from the capture
    (quantity, storage unit, rack).
    """
    capture = _get(session, capture_id)
    if (wine_id is None) == (wine_fields is None):
        raise ValidationError("wine", "give either wine_id (an existing wine) or wine (a new one)")
    try:
        if wine_id is not None:
            wine = session.get(Wine, wine_id)
            if wine is None:
                raise ValidationError("wine_id", "unknown wine")
        else:
            wine = build_wine(session, wine_fields or {}, blend)
        lot = build_lot(
            session,
            wine,
            {
                "quantity": capture.quantity,
                "storage_unit_id": capture.storage_unit_id,
                "rack_number": capture.rack_number,
                **(lot_fields or {}),
            },
        )
        leftover_photo = None
        if capture.photo_path:
            if wine.label_photo_path is None:
                wine.label_photo_path = capture.photo_path  # same file, now the wine's
            else:
                leftover_photo = capture.photo_path
        if capture.barcode and wine.barcode is None:
            wine.barcode = capture.barcode
        session.delete(capture)
        session.commit()
    except BaseException:
        session.rollback()
        raise
    delete_photo_file(data_dir, leftover_photo)
    session.refresh(lot)  # server-side added_at
    return get_wine(session, wine.id), lot
