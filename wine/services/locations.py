"""What the Locations page shows: one storage unit rack by rack, with the open count
(if any) laid over it, the bottles not found yet, and Inbox bottles assigned there."""

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from wine.models import BottleLot, Capture, CountChange, StockCount, StorageUnit, Wine
from wine.services.counts import Tally, current_count, not_found, on_shelf, source_lot, tallies
from wine.services.inventory import search_condition


@dataclass
class LotRow:
    lot: BottleLot
    on_shelf: int
    missing: int  # marked "not here" in this count
    extra: int  # more than recorded, in this count


@dataclass
class PlacedRow:
    change: CountChange  # kind "placed" on this rack


@dataclass
class Rack:
    number: str | None  # None: lots with no rack set
    lots: list[LotRow] = field(default_factory=list)
    placed: list[PlacedRow] = field(default_factory=list)
    counted: bool = False

    @property
    def bottles(self) -> int:
        return sum(r.on_shelf for r in self.lots) + sum(p.change.quantity for p in self.placed)


@dataclass
class NotFound:
    lot: BottleLot
    bottles: int
    earlier: int  # of those, already not found before this count
    since: Any  # date the earlier ones went missing


@dataclass
class UnitTab:
    unit: StorageUnit
    bottles: int
    inbox_bottles: int


@dataclass
class LocationsView:
    units: list[UnitTab]
    unit: StorageUnit | None
    racks: list[Rack]
    not_found: list[NotFound]
    captures: list[Capture]
    count: StockCount | None
    started_at: datetime | None
    changes: int  # bottles changed in the open count
    no_location_bottles: int

    @property
    def not_found_total(self) -> int:
        return sum(n.bottles for n in self.not_found)

    @property
    def racks_counted(self) -> int:
        return sum(1 for r in self.racks if r.counted)

    @property
    def moved(self) -> int:
        return (
            sum(c.quantity for c in self.count.changes if c.kind == "placed") if self.count else 0
        )

    @property
    def extra(self) -> int:
        return sum(c.quantity for c in self.count.changes if c.kind == "extra") if self.count else 0


def rack_sort_key(rack: str | None) -> tuple:
    """Natural order ("2" before "10", "A2" before "A10"); no rack last."""
    if rack is None:
        return (1,)
    parts = re.split(r"(\d+)", rack.casefold())
    return (0, *((0, int(p), "") if p.isdigit() else (1, 0, p) for p in parts if p))


def locations_view(session: Session, unit_id: int | None) -> LocationsView:
    count = current_count(session)
    by_lot: dict[int, Tally] = tallies(count) if count is not None else {}
    changes = list(count.changes) if count is not None else []

    def shelf(lot: BottleLot) -> int:
        return on_shelf(lot, by_lot.get(lot.id, Tally()))

    units = list(session.scalars(select(StorageUnit).order_by(StorageUnit.name)))
    unit = next((u for u in units if u.id == unit_id), units[0] if units else None)

    lots = list(
        session.scalars(
            select(BottleLot)
            .options(selectinload(BottleLot.wine), selectinload(BottleLot.storage_unit))
            .where(BottleLot.storage_unit_id.is_not(None))
        )
    )
    inbox = dict(
        session.execute(
            select(Capture.storage_unit_id, func.sum(Capture.quantity))
            .where(Capture.storage_unit_id.is_not(None))
            .group_by(Capture.storage_unit_id)
        ).all()
    )
    per_unit: dict[int, int] = defaultdict(int)
    for lot in lots:
        per_unit[lot.storage_unit_id] += shelf(lot)
    for c in changes:
        if c.kind == "placed":
            per_unit[c.storage_unit_id] += c.quantity
    tabs = [UnitTab(u, per_unit[u.id], inbox.get(u.id, 0)) for u in units]

    racks: dict[str | None, Rack] = {}
    if unit is not None:
        for lot in lots:
            t = by_lot.get(lot.id, Tally())
            if lot.storage_unit_id != unit.id or (shelf(lot) <= 0 and not (t.missing or t.extra)):
                continue
            rack = racks.setdefault(lot.rack_number, Rack(lot.rack_number))
            rack.lots.append(LotRow(lot, shelf(lot), t.missing, t.extra))
        for c in changes:
            if c.kind == "placed" and c.storage_unit_id == unit.id:
                racks.setdefault(c.rack_number, Rack(c.rack_number)).placed.append(PlacedRow(c))
        ticked = (
            {r.rack_number for r in count.racks if r.storage_unit_id == unit.id} if count else set()
        )
        for rack in racks.values():
            rack.counted = rack.number in ticked
            rack.lots.sort(key=lambda r: (r.lot.wine.producer.casefold(), r.lot.wine.vintage or 0))

    candidates = {lot.id: lot for lot in lots if lot.unaccounted_qty > 0}
    candidates.update({c.lot_id: c.lot for c in changes})
    missing = []
    for lot in candidates.values():
        n = not_found(lot, by_lot.get(lot.id, Tally()))
        if n > 0:
            missing.append(NotFound(lot, n, min(lot.unaccounted_qty, n), lot.unaccounted_since))
    missing.sort(key=lambda m: (m.lot.wine.producer.casefold(), m.lot.id))

    captures = (
        list(
            session.scalars(
                select(Capture)
                .where(Capture.storage_unit_id == unit.id)
                .order_by(Capture.rack_number, Capture.id)
            )
        )
        if unit is not None
        else []
    )
    no_location = session.scalar(
        select(func.coalesce(func.sum(BottleLot.quantity), 0)).where(
            BottleLot.storage_unit_id.is_(None)
        )
    )
    return LocationsView(
        units=tabs,
        unit=unit,
        racks=sorted(racks.values(), key=lambda r: rack_sort_key(r.number)),
        not_found=missing,
        captures=captures,
        count=count,
        started_at=count.started_at if count else None,
        changes=sum(c.quantity for c in changes),
        no_location_bottles=no_location or 0,
    )


def search_for_rack(
    session: Session, q: str, unit_id: int, rack: str | None, limit: int = 8
) -> list[dict[str, Any]]:
    """Cellar wines matching `q`, each with where a bottle found on this rack
    would come from ("move" from a lot elsewhere, or an "extra" bottle)."""
    if not q.strip():
        return []
    count = current_count(session)
    wines = session.scalars(
        select(Wine)
        .options(selectinload(Wine.lots).selectinload(BottleLot.storage_unit))
        .where(search_condition(q), Wine.lots.any())
        .order_by(Wine.producer, Wine.vintage)
        .limit(limit)
    )
    return [{"wine": w, "source": source_lot(session, count, w, unit_id, rack)} for w in wines]
