"""Inventory browsing: filter, sort and page the wine list."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

from sqlalchemy import ColumnElement, Select, and_, exists, false, func, not_, or_, select
from sqlalchemy.orm import Session, selectinload

from wine.models import BottleLot, Wine, WineType, WineVarietal
from wine.services.drink_window import DEFAULT_SOON_YEARS, DrinkStatus, drink_status
from wine.services.search import contains, equals_folded

StockFilter = Literal["true", "false", "any"]

SORT_KEYS = ("producer", "vintage", "added", "drink_to", "value")


@dataclass(frozen=True)
class WineFilters:
    q: str | None = None
    types: Sequence[WineType] = ()
    country: str | None = None
    region: str | None = None
    varietal_id: int | None = None
    storage_unit_id: int | None = None
    vintage_min: int | None = None
    vintage_max: int | None = None
    in_stock: StockFilter = "true"
    drink_statuses: Sequence[DrinkStatus] = field(default_factory=tuple)


# Per-wine totals, computed once in SQL and joined onto the wine list.
_stock = (
    select(
        BottleLot.wine_id.label("wine_id"),
        func.sum(BottleLot.quantity).label("bottles"),
        func.sum(BottleLot.quantity * func.coalesce(BottleLot.purchase_price_cents, 0)).label(
            "value_cents"
        ),
    )
    .group_by(BottleLot.wine_id)
    .subquery("stock")
)
_bottles = func.coalesce(_stock.c.bottles, 0)
_value = func.coalesce(_stock.c.value_cents, 0)


def drink_status_condition(
    status: DrinkStatus, today: date, soon_years: int = DEFAULT_SOON_YEARS
) -> ColumnElement[bool]:
    """SQL twin of drink_status(); tests check they agree on every case."""
    year = today.year
    frm, to = Wine.drink_from_year, Wine.drink_to_year
    unknown = and_(frm.is_(None), to.is_(None))
    not_ready = and_(frm.is_not(None), frm > year)
    opened = not_(not_ready)
    past = and_(opened, to.is_not(None), to < year)
    soon = and_(opened, to.is_not(None), to >= year, to - year <= soon_years)
    return {
        DrinkStatus.UNKNOWN: unknown,
        DrinkStatus.NOT_READY: not_ready,
        DrinkStatus.PAST: past,
        DrinkStatus.DRINK_SOON: soon,
        DrinkStatus.READY: and_(not_(unknown), opened, or_(to.is_(None), to - year > soon_years)),
    }[status]


def _apply_filters(stmt: Select, f: WineFilters, today: date, soon_years: int) -> Select:
    if f.q and f.q.strip():
        stmt = stmt.where(contains([Wine.producer, Wine.wine_name, Wine.region, Wine.country], f.q))
    if f.types:
        stmt = stmt.where(Wine.wine_type.in_(list(f.types)))
    if f.country:
        stmt = stmt.where(equals_folded(Wine.country, f.country))
    if f.region:
        stmt = stmt.where(equals_folded(Wine.region, f.region))
    if f.varietal_id is not None:
        stmt = stmt.where(
            exists().where(
                WineVarietal.wine_id == Wine.id, WineVarietal.varietal_id == f.varietal_id
            )
        )
    if f.storage_unit_id is not None:
        # "What's in this fridge": only lots that still hold bottles count.
        stmt = stmt.where(
            exists().where(
                BottleLot.wine_id == Wine.id,
                BottleLot.storage_unit_id == f.storage_unit_id,
                BottleLot.quantity > 0,
            )
        )
    if f.vintage_min is not None:
        stmt = stmt.where(Wine.vintage >= f.vintage_min)  # NV (NULL) drops out
    if f.vintage_max is not None:
        stmt = stmt.where(Wine.vintage <= f.vintage_max)
    if f.in_stock == "true":
        stmt = stmt.where(_bottles > 0)
    elif f.in_stock == "false":
        stmt = stmt.where(_bottles == 0)
    if f.drink_statuses:
        stmt = stmt.where(
            or_(false(), *(drink_status_condition(s, today, soon_years) for s in f.drink_statuses))
        )
    return stmt


def _order_by(sort: str) -> list:
    descending = sort.startswith("-")
    key = sort.removeprefix("-")
    if key not in SORT_KEYS:
        raise ValueError(f"unknown sort key {key!r}")
    primary = {
        "producer": Wine.producer.collate("NOCASE"),
        "vintage": Wine.vintage,
        "added": Wine.created_at,
        "drink_to": Wine.drink_to_year,
        "value": _value,
    }[key]
    primary = primary.desc() if descending else primary.asc()
    if key in ("vintage", "drink_to"):
        primary = primary.nulls_last()  # NV / no window at the end either way
    tiebreak = [
        Wine.producer.collate("NOCASE"),
        Wine.wine_name.collate("NOCASE"),
        Wine.vintage,
        Wine.id,
    ]
    return [primary, *tiebreak]


def search_wines(
    session: Session,
    filters: WineFilters,
    *,
    sort: str = "producer",
    limit: int = 50,
    offset: int = 0,
    today: date,
    soon_years: int = DEFAULT_SOON_YEARS,
) -> tuple[list[dict[str, Any]], int]:
    base = _apply_filters(
        select(Wine.id).outerjoin(_stock, _stock.c.wine_id == Wine.id), filters, today, soon_years
    )
    total = session.scalar(select(func.count()).select_from(base.subquery())) or 0

    rows = session.execute(
        select(Wine, _bottles, _value)
        .outerjoin(_stock, _stock.c.wine_id == Wine.id)
        .where(Wine.id.in_(base.scalar_subquery()))
        .options(selectinload(Wine.varietals), selectinload(Wine.lots))
        .order_by(*_order_by(sort))
        .limit(limit)
        .offset(offset)
    ).all()
    return [_item(wine, bottles, value, today, soon_years) for wine, bottles, value in rows], total


def _item(wine: Wine, bottles: int, value: int, today: date, soon_years: int) -> dict[str, Any]:
    locations: dict[tuple[int | None, str | None], dict[str, Any]] = {}
    for lot in wine.lots:
        if lot.quantity <= 0:
            continue
        key = (lot.storage_unit_id, lot.rack_number)
        entry = locations.setdefault(
            key, {"storage_unit": lot.storage_unit, "rack_number": lot.rack_number, "quantity": 0}
        )
        entry["quantity"] += lot.quantity
    return {
        "id": wine.id,
        "producer": wine.producer,
        "wine_name": wine.wine_name,
        "vintage": wine.vintage,
        "wine_type": wine.wine_type.value,
        "region": wine.region,
        "country": wine.country,
        "volume_ml": wine.volume_ml,
        "drink_from_year": wine.drink_from_year,
        "drink_to_year": wine.drink_to_year,
        "drink_status": drink_status(
            wine.drink_from_year, wine.drink_to_year, today, soon_years
        ).value,
        "bottles_on_hand": bottles,
        "bottles_not_found": sum(lot.unaccounted_qty for lot in wine.lots),
        "value_cents": value,
        "varietals": [wv.varietal.name for wv in wine.varietals],
        "locations": sorted(
            locations.values(),
            key=lambda e: (
                e["storage_unit"] is None,
                e["storage_unit"].name.casefold() if e["storage_unit"] else "",
                e["rack_number"] or "",
            ),
        ),
        "created_at": wine.created_at,
    }
