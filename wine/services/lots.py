"""Bottle lots: one purchase of a wine, with quantity on hand and location."""

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from wine.exceptions import ConflictError, NotFoundError
from wine.models import BottleLot, StorageUnit, TastingEvent, Wine
from wine.validation import ValidationError

EDITABLE_FIELDS = frozenset(
    {
        "quantity",
        "purchase_date",
        "purchase_price_cents",
        "purchase_source",
        "storage_unit_id",
        "rack_number",
    }
)


def _get_lot(session: Session, lot_id: int) -> BottleLot:
    lot = session.get(BottleLot, lot_id)
    if lot is None:
        raise NotFoundError("lot", lot_id)
    return lot


def _apply(session: Session, lot: BottleLot, fields: dict[str, Any]) -> None:
    unknown = set(fields) - EDITABLE_FIELDS
    if unknown:
        raise ValidationError(sorted(unknown)[0], "is not an editable field")
    if "storage_unit_id" in fields:
        unit_id = fields["storage_unit_id"]
        unit = None if unit_id is None else session.get(StorageUnit, unit_id)
        if unit_id is not None and unit is None:
            raise ValidationError("storage_unit_id", "unknown storage unit")
        lot.storage_unit = unit
    for name, value in fields.items():
        if name != "storage_unit_id":
            setattr(lot, name, value)


def get_lot(session: Session, lot_id: int) -> BottleLot:
    return _get_lot(session, lot_id)


def build_lot(session: Session, wine: Wine, fields: dict[str, Any]) -> BottleLot:
    """A new lot added to the session but not committed (shared with Inbox processing)."""
    if fields.get("quantity") is None or fields["quantity"] < 1:
        # 0 is allowed later (a finished lot kept for history), not on purchase.
        raise ValidationError("quantity", "must be at least 1 for a new lot")
    lot = BottleLot(wine=wine, quantity=fields["quantity"])
    # Add before _apply: its storage-unit lookup can autoflush, and SQLAlchemy 2
    # doesn't cascade a new object into the session via the wine backref.
    session.add(lot)
    _apply(session, lot, fields)
    return lot


def create_lot(session: Session, wine_id: int, fields: dict[str, Any]) -> BottleLot:
    wine = session.get(Wine, wine_id)
    if wine is None:
        raise NotFoundError("wine", wine_id)
    lot = build_lot(session, wine, fields)
    session.commit()
    session.refresh(lot)  # server-side added_at
    return lot


def update_lot(session: Session, lot_id: int, fields: dict[str, Any]) -> BottleLot:
    """Correct quantity/price, or move the lot (storage unit and/or rack)."""
    lot = _get_lot(session, lot_id)
    _apply(session, lot, fields)
    session.commit()
    return lot


def move_bottles(
    session: Session,
    lot_id: int,
    *,
    quantity: int = 1,
    storage_unit_id: int | None,
    rack_number: str | None,
) -> BottleLot:
    """Move some of a lot's bottles to another location; returns the lot they're in now.

    The bottles keep their purchase details. They join a lot of the same wine and
    purchase already at the destination, or else the whole lot moves (if they're
    all of it) or splits off into a new lot. Bottles not found in a stock count
    stay with the original lot.
    """
    lot = _get_lot(session, lot_id)
    if quantity < 1 or quantity > lot.quantity:
        raise ValidationError("quantity", f"must be between 1 and {lot.quantity}")
    if storage_unit_id is not None and session.get(StorageUnit, storage_unit_id) is None:
        raise ValidationError("storage_unit_id", "unknown storage unit")
    if (storage_unit_id, rack_number) == (lot.storage_unit_id, lot.rack_number):
        raise ValidationError("storage_unit_id", "is where these bottles already are")

    same_purchase = (
        BottleLot.wine_id == lot.wine_id,
        BottleLot.id != lot.id,
        BottleLot.storage_unit_id.is_not_distinct_from(storage_unit_id),
        BottleLot.rack_number.is_not_distinct_from(rack_number),
        BottleLot.purchase_date.is_not_distinct_from(lot.purchase_date),
        BottleLot.purchase_price_cents.is_not_distinct_from(lot.purchase_price_cents),
        BottleLot.purchase_source.is_not_distinct_from(lot.purchase_source),
    )
    target = session.scalars(select(BottleLot).where(*same_purchase).order_by(BottleLot.id)).first()
    if target is None and quantity == lot.quantity:
        _apply(session, lot, {"storage_unit_id": storage_unit_id, "rack_number": rack_number})
        target = lot
    else:
        if target is None:
            target = build_lot(
                session,
                lot.wine,
                {
                    "quantity": quantity,
                    "storage_unit_id": storage_unit_id,
                    "rack_number": rack_number,
                    "purchase_date": lot.purchase_date,
                    "purchase_price_cents": lot.purchase_price_cents,
                    "purchase_source": lot.purchase_source,
                },
            )
        else:
            target.quantity += quantity
        lot.quantity -= quantity
    session.commit()
    return target


def delete_lot(session: Session, lot_id: int) -> None:
    lot = _get_lot(session, lot_id)
    tastings = session.scalar(select(func.count()).where(TastingEvent.bottle_lot_id == lot_id))
    if tastings:
        raise ConflictError(
            "This lot has tastings recorded against it and can't be deleted. "
            "Set its quantity to 0 instead to keep the history.",
            {"tasting_count": tastings},
        )
    session.delete(lot)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise ConflictError("This lot is in use and can't be deleted.") from None
