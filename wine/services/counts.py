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
from wine.models import (
    BottleLot,
    CountChange,
    CountRack,
    StockCount,
    StorageUnit,
    TastingEvent,
    Wine,
)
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


def tallies(count: StockCount) -> dict[int, Tally]:
    by_lot: dict[int, Tally] = defaultdict(Tally)
    for change in count.changes:
        t = by_lot[change.lot_id]
        if change.kind == "missing":
            t.missing += change.quantity
        elif change.kind == "extra":
            t.extra += change.quantity
        elif not change.is_new_bottle:
            t.placed_out += change.quantity
    return by_lot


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
    _append_change(
        session,
        count,
        kind=kind,
        lot_id=lot_id,
        quantity=quantity,
        storage_unit_id=storage_unit_id,
        rack_number=rack_number,
        is_new_bottle=is_new_bottle,
    )
    session.commit()
    return count


def _append_change(
    session: Session,
    count: StockCount,
    *,
    kind: str,
    lot_id: int,
    quantity: int = 1,
    storage_unit_id: int | None = None,
    rack_number: str | None = None,
    is_new_bottle: bool = False,
) -> CountChange:
    """Check and add one change to the count, without committing."""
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
        lot_id=lot.id,  # tallies() reads it before the flush
        quantity=quantity,
        storage_unit=unit,
        rack_number=rack_number,
        is_new_bottle=is_new_bottle,
    )
    change.validate()  # field combinations, before the numbers below

    t = tallies(count)[lot.id]
    if kind == "missing" and quantity > on_shelf(lot, t):
        raise ValidationError(
            "quantity", f"only {on_shelf(lot, t)} of this lot are on the shelf to mark missing"
        )
    if kind == "placed" and not is_new_bottle and quantity > not_found(lot, t):
        raise ValidationError("quantity", f"only {not_found(lot, t)} of this lot are not found yet")
    count.changes.append(change)
    return change


def remove_change(session: Session, change_id: int) -> StockCount:
    """Undo one change. Refused if bottles it made "not found" were already placed."""
    count = _open_count(session)
    change = next((c for c in count.changes if c.id == change_id), None)
    if change is None:
        raise NotFoundError("count change", change_id)
    t = tallies(count)[change.lot_id]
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


# --- what the Locations page's buttons do -----------------------------------------------
# The page starts a count with its first change, and turns − / + / "Found one
# here" into the change records above. Each is one transaction.


def ensure_count(session: Session) -> StockCount:
    """The open count, or a new one (the first change on the Locations page starts it)."""
    count = current_count(session)
    return count if count is not None else start_count(session)


def _latest(count: StockCount, lot_id: int, kind: str) -> CountChange | None:
    return next((c for c in reversed(count.changes) if c.lot_id == lot_id and c.kind == kind), None)


def step(session: Session, lot_id: int, direction: int) -> StockCount:
    """− (direction -1): takes back a bottle counted as extra, else one isn't here.
    + (direction +1): a bottle marked missing turned up after all, else one more
    than recorded."""
    count = ensure_count(session)
    lot = session.get(BottleLot, lot_id)
    if lot is None:
        raise NotFoundError("lot", lot_id)
    t = tallies(count)[lot_id]
    if direction < 0:
        extra = _latest(count, lot_id, "extra")
        if extra is not None:
            return _undo_one(session, extra)
        if on_shelf(lot, t) <= 0:
            raise ConflictError("There are no bottles of this lot left on the shelf.")
        return add_change(session, kind="missing", lot_id=lot_id)
    missing = _latest(count, lot_id, "missing")
    if missing is not None and not_found(lot, t) > 0:
        return _undo_one(session, missing)
    return add_change(session, kind="extra", lot_id=lot_id)


def _undo_one(session: Session, change: CountChange) -> StockCount:
    """Take one bottle off a change: remove it, or shrink one that covers several
    (made through the API)."""
    if change.quantity == 1:
        return remove_change(session, change.id)
    change.quantity -= 1
    session.commit()
    return change.count


def place(
    session: Session, lot_id: int, storage_unit_id: int, rack_number: str | None
) -> StockCount:
    """A bottle from Not found yet is on this rack. Back on its own rack, that
    just undoes a "missing"; anywhere else it's placed there."""
    count = ensure_count(session)
    lot = session.get(BottleLot, lot_id)
    if lot is None:
        raise NotFoundError("lot", lot_id)
    rack = clean_text(rack_number, "rack_number", max_len=50)
    missing = _latest(count, lot_id, "missing")
    if _same_place(lot, storage_unit_id, rack) and missing is not None:
        return _undo_one(session, missing)
    return add_change(
        session, kind="placed", lot_id=lot_id, storage_unit_id=storage_unit_id, rack_number=rack
    )


def source_lot(
    session: Session, count: StockCount | None, wine: Wine, storage_unit_id: int, rack: str | None
) -> BottleLot | None:
    """Where a bottle of this wine found on this rack most likely came from: a
    lot of it elsewhere that still has bottles on the shelf."""
    by_lot = tallies(count) if count is not None else {}
    for lot in sorted(wine.lots, key=lambda x: -x.id):
        if (
            not _same_place(lot, storage_unit_id, rack)
            and on_shelf(lot, by_lot.get(lot.id, Tally())) > 0
        ):
            return lot
    return None


def found_here(
    session: Session, wine_id: int, storage_unit_id: int, rack_number: str | None
) -> StockCount:
    """A bottle of this wine is on this rack, though none is missing: it moved
    here from another lot (missing there, placed here, together), or, if none
    is on a shelf anywhere, it's an extra bottle not on record."""
    count = ensure_count(session)
    wine = session.get(Wine, wine_id)
    if wine is None:
        raise NotFoundError("wine", wine_id)
    if not wine.lots:
        raise ValidationError(
            "wine_id", "this wine has no bottles on record; use Add bottles on its page"
        )
    rack = clean_text(rack_number, "rack_number", max_len=50)
    source = source_lot(session, count, wine, storage_unit_id, rack)
    try:
        if source is not None:
            here = {"storage_unit_id": storage_unit_id, "rack_number": rack}
            _append_change(session, count, kind="missing", lot_id=source.id)
            _append_change(session, count, kind="placed", lot_id=source.id, **here)
        else:
            newest = max(wine.lots, key=lambda x: x.id)
            _append_change(
                session,
                count,
                kind="placed",
                lot_id=newest.id,
                storage_unit_id=storage_unit_id,
                rack_number=rack,
                is_new_bottle=True,
            )
        session.commit()
    except BaseException:
        session.rollback()
        raise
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
    by_lot = tallies(count)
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
                "on_shelf": on_shelf(lot, by_lot[lot.id]),
                "not_found": not_found(lot, by_lot[lot.id]),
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
    by_lot = tallies(count)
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
            t = by_lot[lot.id]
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
