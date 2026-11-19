"""Logging tastings. Consuming a bottle and recording the tasting are one transaction."""

from datetime import date, timedelta
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from wine.exceptions import ConflictError, NotFoundError
from wine.models import BottleLot, TastingEvent, Wine
from wine.services.photos import delete_photo_file
from wine.validation import ValidationError

EDITABLE_FIELDS = frozenset({"date", "rating", "notes"})

# log_tasting's default date: the day it's logged. None means the date is unknown.
TODAY: Literal["today"] = "today"


def _check_date(value: date | None) -> None:
    # One day of slack so a late-evening entry isn't refused across time zones.
    if value is not None and value > date.today() + timedelta(days=1):
        raise ValidationError("date", "can't be in the future")


def _get_tasting(session: Session, tasting_id: int) -> TastingEvent:
    tasting = session.get(TastingEvent, tasting_id)
    if tasting is None:
        raise NotFoundError("tasting", tasting_id)
    return tasting


def _choose_lot(
    session: Session, wine: Wine, bottle_lot_id: int | None, consume: bool
) -> BottleLot | None:
    if not consume:
        if bottle_lot_id is not None:
            raise ValidationError("bottle_lot_id", "must be omitted when consume is false")
        return None

    if bottle_lot_id is not None:
        lot = session.get(BottleLot, bottle_lot_id)
        if lot is None:
            raise ValidationError("bottle_lot_id", "unknown lot")
        if lot.wine_id != wine.id:
            raise ValidationError("bottle_lot_id", "lot belongs to a different wine")
        if lot.quantity < 1:
            raise ConflictError(
                "That lot has no bottles left.", {"bottle_lot_id": lot.id, "quantity": 0}
            )
        return lot

    stocked = list(
        session.scalars(
            select(BottleLot)
            .where(BottleLot.wine_id == wine.id, BottleLot.quantity > 0)
            .order_by(BottleLot.id)
        )
    )
    if len(stocked) > 1:
        raise ValidationError(
            "bottle_lot_id",
            "this wine has bottles in several lots; choose one of "
            + ", ".join(str(lot.id) for lot in stocked),
        )
    # Exactly one stocked lot: use it. None: nothing to decrement, log without a lot.
    return stocked[0] if stocked else None


def _commit_or_out_of_stock(session: Session, lot: BottleLot | None) -> None:
    try:
        session.commit()
    except IntegrityError:
        # quantity >= 0 CHECK: someone else took the last bottle concurrently.
        session.rollback()
        raise ConflictError(
            "That lot has no bottles left.", {"bottle_lot_id": lot.id if lot else None}
        ) from None


def get_tasting(session: Session, tasting_id: int) -> TastingEvent:
    return _get_tasting(session, tasting_id)


def log_tasting(
    session: Session,
    wine_id: int,
    *,
    date_: date | None | Literal["today"] = TODAY,
    rating: float | None = None,
    notes: str | None = None,
    bottle_lot_id: int | None = None,
    consume: bool = True,
) -> TastingEvent:
    """Record a tasting and, if a lot is involved, take one bottle from it — atomically."""
    wine = session.get(Wine, wine_id)
    if wine is None:
        raise NotFoundError("wine", wine_id)
    if date_ == TODAY:
        date_ = date.today()
    _check_date(date_)
    lot = _choose_lot(session, wine, bottle_lot_id, consume)

    tasting = TastingEvent(
        wine_id=wine.id,
        bottle_lot_id=lot.id if lot else None,
        date=date_,
        rating=rating,
        notes=notes,
    )
    if lot is not None:
        # Evaluated in SQL (quantity = quantity - 1), so concurrent tastings
        # can't both take the last bottle: the second hits the CHECK constraint.
        lot.quantity = BottleLot.quantity - 1
    session.add(tasting)
    _commit_or_out_of_stock(session, lot)
    if lot is not None:
        session.refresh(lot)
    return tasting


def update_tasting(session: Session, tasting_id: int, fields: dict[str, Any]) -> TastingEvent:
    tasting = _get_tasting(session, tasting_id)
    unknown = set(fields) - EDITABLE_FIELDS
    if unknown:
        raise ValidationError(sorted(unknown)[0], "is not an editable field")
    if "date" in fields:
        _check_date(fields["date"])
    for name, value in fields.items():
        setattr(tasting, name, value)
    session.commit()
    return tasting


def delete_tasting(
    session: Session, tasting_id: int, data_dir: Path | None = None
) -> BottleLot | None:
    """Remove a tasting and put its bottle back in its lot. Returns that lot, if any.

    Its photo file is deleted too when data_dir is given.
    """
    tasting = _get_tasting(session, tasting_id)
    photo = tasting.photo_path
    lot = session.get(BottleLot, tasting.bottle_lot_id) if tasting.bottle_lot_id else None
    if lot is not None:
        lot.quantity = BottleLot.quantity + 1
    session.delete(tasting)
    session.commit()
    if data_dir is not None:
        delete_photo_file(data_dir, photo)
    if lot is not None:
        session.refresh(lot)
    return lot


def recently_opened(session: Session, limit: int = 5) -> list[int]:
    """The wines bottles were last opened from (tastings that took a bottle),
    newest first, each once."""
    rows = session.execute(
        select(TastingEvent.wine_id)
        .where(TastingEvent.bottle_lot_id.is_not(None))
        .order_by(TastingEvent.date.desc().nulls_last(), TastingEvent.id.desc())
        .limit(limit * 10)
    ).scalars()
    seen: list[int] = []
    for wine_id in rows:
        if wine_id not in seen:
            seen.append(wine_id)
        if len(seen) == limit:
            break
    return seen
