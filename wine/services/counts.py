"""Stock counts: walk the racks, record what's missing or extra, then apply it all at once.

A count is a draft saved as you go (from any device). Nothing touches the
lots until it's finished; changes are differences, so tastings logged in the
meantime still add up. Per lot, while counting:

    on the shelf  = quantity - missing + extra
    not found yet = unaccounted_qty + missing - placed (from this lot)
"""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from wine.exceptions import ConflictError, NotFoundError
from wine.models import BottleLot, CountChange, CountRack, StockCount, StorageUnit, TastingEvent
from wine.models.count import CHANGE_KINDS
from wine.validation import ValidationError, clean_text

RESOLUTIONS = ("keep", "drunk", "gone")
DRUNK_NOTE = "Not found during a stock count."


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


@dataclass
class Tally:
    """One lot's pending changes in the open count."""

    missing: int = 0
    extra: int = 0
    placed_out: int = 0  # placed elsewhere from this lot's not-found bottles


def _tallies(count: StockCount) -> dict[int, Tally]:
    tallies: dict[int, Tally] = defaultdict(Tally)
    for change in count.changes:
        t = tallies[change.lot_id]
        if change.kind == "missing":
            t.missing += change.quantity
        elif change.kind == "extra":
            t.extra += change.quantity
        elif not change.is_new_bottle:
            t.placed_out += change.quantity
    return tallies


def on_shelf(lot: BottleLot, t: Tally) -> int:
    return lot.quantity - t.missing + t.extra


def not_found(lot: BottleLot, t: Tally) -> int:
    return lot.unaccounted_qty + t.missing - t.placed_out


# --- open / cancel -----------------------------------------------------------------


def current_count(session: Session) -> StockCount | None:
    return session.scalar(select(StockCount).where(StockCount.is_open.is_(True)))


def _open_count(session: Session) -> StockCount:
    count = current_count(session)
    if count is None:
        raise ConflictError("No stock count is in progress. Start one first.")
    return count


def start_count(session: Session) -> StockCount:
    existing = current_count(session)
    if existing is not None:
        raise ConflictError("A stock count is already in progress.", {"count_id": existing.id})
    count = StockCount()
    session.add(count)
    try:
        session.commit()
    except IntegrityError:
        # Lost a race with another device starting one (UNIQUE is_open).
        session.rollback()
        raise ConflictError("A stock count is already in progress.") from None
    return count


def cancel_count(session: Session) -> None:
    session.delete(_open_count(session))
    session.commit()


# --- changes ------------------------------------------------------------------------


def add_change(
    session: Session,
    *,
    kind: str,
    lot_id: int,
    quantity: int = 1,
    storage_unit_id: int | None = None,
    rack_number: str | None = None,
    is_new_bottle: bool = False,
) -> StockCount:
    count = _open_count(session)
    if kind not in CHANGE_KINDS:
        raise ValidationError("kind", f"must be one of: {', '.join(CHANGE_KINDS)}")
    lot = session.get(BottleLot, lot_id)
    if lot is None:
        raise ValidationError("lot_id", "unknown lot")
    unit = None
    if storage_unit_id is not None:
        unit = session.get(StorageUnit, storage_unit_id)
        if unit is None:
            raise ValidationError("storage_unit_id", "unknown storage unit")

    change = CountChange(
        kind=kind,
        lot=lot,
        quantity=quantity,
        storage_unit=unit,
        rack_number=rack_number,
        is_new_bottle=is_new_bottle,
    )
    change.validate()  # field combinations, before the numbers below

    t = _tallies(count)[lot.id]
    if kind == "missing" and quantity > on_shelf(lot, t):
        raise ValidationError(
            "quantity", f"only {on_shelf(lot, t)} of this lot are on the shelf to mark missing"
        )
    if kind == "placed" and not is_new_bottle and quantity > not_found(lot, t):
        raise ValidationError("quantity", f"only {not_found(lot, t)} of this lot are not found yet")
    count.changes.append(change)
    session.commit()
    return count


def remove_change(session: Session, change_id: int) -> StockCount:
    """Undo one change. Refused if bottles it made "not found" were already placed."""
    count = _open_count(session)
    change = next((c for c in count.changes if c.id == change_id), None)
    if change is None:
        raise NotFoundError("count change", change_id)
    t = _tallies(count)[change.lot_id]
    if change.kind == "missing" and not_found(change.lot, t) - change.quantity < 0:
        raise ConflictError(
            "Some of these bottles were already found on another rack. Undo that first.",
            {"lot_id": change.lot_id},
        )
    if change.kind == "extra" and on_shelf(change.lot, t) - change.quantity < 0:
        raise ConflictError(
            "Some of these bottles were since marked missing. Undo that first.",
            {"lot_id": change.lot_id},
        )
    count.changes.remove(change)
    session.commit()
    return count


# --- racks ticked "Counted" -------------------------------------------------------------


def set_rack_counted(
    session: Session, storage_unit_id: int, rack_number: str | None, counted: bool
) -> StockCount:
    count = _open_count(session)
    if session.get(StorageUnit, storage_unit_id) is None:
        raise ValidationError("storage_unit_id", "unknown storage unit")
    rack = clean_text(rack_number, "rack_number", max_len=50)
    # Looked up in Python: the UNIQUE constraint treats NULL racks as distinct.
    existing = next(
        (r for r in count.racks if r.storage_unit_id == storage_unit_id and r.rack_number == rack),
        None,
    )
    if counted and existing is None:
        count.racks.append(CountRack(storage_unit_id=storage_unit_id, rack_number=rack))
    elif not counted and existing is not None:
        count.racks.remove(existing)
    session.commit()
    return count


# --- state for the UI -------------------------------------------------------------------


def count_state(session: Session, count: StockCount) -> dict[str, Any]:
    """The open count: its changes, ticked racks, and per-lot numbers for every lot
    with changes or with bottles still not found from an earlier count."""
    tallies = _tallies(count)
    earlier = session.scalars(select(BottleLot).where(BottleLot.unaccounted_qty > 0))
    lots = {lot.id: lot for lot in earlier}
    lots.update({c.lot_id: c.lot for c in count.changes})
    return {
        "id": count.id,
        "started_at": count.started_at,
        "changes": count.changes,
        "racks": count.racks,
        "lots": [
            {
                "lot": lot,
                "recorded_quantity": lot.quantity,
                "on_shelf": on_shelf(lot, tallies[lot.id]),
                "not_found": not_found(lot, tallies[lot.id]),
            }
            for lot in sorted(lots.values(), key=lambda lot: lot.id)
        ],
    }


# --- finish ---------------------------------------------------------------------------------


def _same_place(lot: BottleLot, unit_id: int, rack: str | None) -> bool:
    return lot.storage_unit_id == unit_id and lot.rack_number == rack


def finish_count(
    session: Session, resolutions: Mapping[int, str], today: date | None = None
) -> dict[str, Any]:
    """Apply the count in one transaction.

    `resolutions` says what happened to each lot's bottles still not found:
    "keep" (default: keep looking), "drunk" (logs undated tastings) or "gone".
    """
    today = today or date.today()
    count = _open_count(session)
    tallies = _tallies(count)
    lots = {
        lot.id: lot
        for lot in session.scalars(select(BottleLot).where(BottleLot.unaccounted_qty > 0))
    }
    lots.update({c.lot_id: c.lot for c in count.changes})
    for lot_id, resolution in resolutions.items():
        if lot_id not in lots:
            raise ValidationError(f"resolutions.{lot_id}", "this lot has nothing to resolve")
        if resolution not in RESOLUTIONS:
            raise ValidationError(
                f"resolutions.{lot_id}", f"must be one of: {', '.join(RESOLUTIONS)}"
            )

    summary = {"bottles_drunk": 0, "bottles_gone": 0, "bottles_not_found": 0}
    try:
        # 1. Shelf counts and the not-found pool, from each lot's current quantity.
        pools: dict[int, int] = {}
        for lot in lots.values():
            t = tallies[lot.id]
            # A bottle marked missing may since have been logged as opened from
            # this lot (quantity already went down): don't take it off twice.
            missing = min(t.missing, max(lot.quantity + t.extra, 0))
            lot.quantity = lot.quantity + t.extra - missing
            # Placed bottles were physically found, so they count even if the
            # pool came up short because of that clamp.
            pools[lot.id] = max(lot.unaccounted_qty + missing - t.placed_out, 0)

        # 2. Bottles found on another rack join a lot of that wine there, or start one.
        for change in count.changes:
            if change.kind != "placed":
                continue
            source = change.lot
            unit_id, rack = change.storage_unit_id, change.rack_number
            target = (
                source
                if _same_place(source, unit_id, rack)
                else next((x for x in source.wine.lots if _same_place(x, unit_id, rack)), None)
            )
            if target is not None:
                target.quantity += change.quantity
            else:
                copied = (
                    {}
                    if change.is_new_bottle
                    else {
                        "purchase_date": source.purchase_date,
                        "purchase_price_cents": source.purchase_price_cents,
                        "purchase_source": source.purchase_source,
                    }
                )
                new_lot = BottleLot(
                    wine_id=source.wine_id,
                    quantity=change.quantity,
                    storage_unit_id=unit_id,
                    rack_number=rack,
                    **copied,
                )
                source.wine.lots.append(new_lot)
                session.add(new_lot)

        # 3. What happened to bottles still not found.
        for lot in lots.values():
            remaining = pools[lot.id]
            resolution = resolutions.get(lot.id, "keep")
            if remaining and resolution == "keep":
                if not lot.unaccounted_qty:
                    lot.unaccounted_since = today
                lot.unaccounted_qty = remaining
                summary["bottles_not_found"] += remaining
                continue
            if remaining and resolution == "drunk":
                session.add_all(
                    TastingEvent(
                        wine_id=lot.wine_id, bottle_lot_id=lot.id, date=None, notes=DRUNK_NOTE
                    )
                    for _ in range(remaining)
                )
                summary["bottles_drunk"] += remaining
            elif remaining:
                summary["bottles_gone"] += remaining
            lot.unaccounted_qty = 0
            lot.unaccounted_since = None

        count.finished_at = _utcnow()
        count.is_open = None
        session.commit()
    except BaseException:
        session.rollback()
        raise
    return {"id": count.id, "finished_at": count.finished_at, **summary}
