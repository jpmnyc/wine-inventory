"""Inventory browsing: filter, sort and page the wine list; chip counts and totals."""

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any, Literal

from sqlalchemy import (
    ColumnElement,
    Select,
    String,
    and_,
    cast,
    exists,
    false,
    func,
    not_,
    or_,
    select,
)
from sqlalchemy.orm import Session, selectinload

from wine.models import BottleLot, StorageUnit, Varietal, Wine, WineType, WineVarietal
from wine.services.drink_window import DEFAULT_SOON_YEARS, DrinkStatus, drink_status
from wine.services.search import equals_folded, like_pattern

StockFilter = Literal["true", "false", "any"]

SORT_KEYS = ("producer", "vintage", "region", "bottles", "added", "drink_to", "value")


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
    flagged: bool = False  # only wines flagged for follow-up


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


def search_condition(q: str) -> ColumnElement[bool]:
    """Every word of `q` appears in the producer, name, region, country, a grape or
    the vintage — ignoring case and accents. "ridge 2019" finds the Ridge 2019."""
    conditions = []
    for word in q.split():
        pattern = like_pattern(word)
        texts = [Wine.producer, Wine.wine_name, Wine.region, Wine.country]
        conditions.append(
            or_(
                *(func.fold(col).like(pattern, escape="\\") for col in texts),
                cast(Wine.vintage, String).like(pattern, escape="\\"),
                exists().where(
                    WineVarietal.wine_id == Wine.id,
                    WineVarietal.varietal_id == Varietal.id,
                    func.fold(Varietal.name).like(pattern, escape="\\"),
                ),
            )
        )
    return and_(*conditions)


def _apply_filters(stmt: Select, f: WineFilters, today: date, soon_years: int) -> Select:
    if f.q and f.q.strip():
        stmt = stmt.where(search_condition(f.q))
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
    if f.flagged:
        stmt = stmt.where(Wine.follow_up_at.is_not(None))
    return stmt


def _order_by(sort: str) -> list:
    descending = sort.startswith("-")
    key = sort.removeprefix("-")
    if key not in SORT_KEYS:
        raise ValueError(f"unknown sort key {key!r}")
    primary = {
        "producer": Wine.producer.collate("NOCASE"),
        "vintage": Wine.vintage,
        "region": Wine.region.collate("NOCASE"),
        "bottles": _bottles,
        "added": Wine.created_at,
        "drink_to": Wine.drink_to_year,
        "value": _value,
    }[key]
    primary = primary.desc() if descending else primary.asc()
    if key in ("vintage", "region", "drink_to"):
        primary = primary.nulls_last()  # NV / no region / no window at the end either way
    tiebreak = [
        Wine.producer.collate("NOCASE"),
        Wine.wine_name.collate("NOCASE"),
        Wine.vintage,
        Wine.id,
    ]
    return [primary, *tiebreak]


def _matching_ids(f: WineFilters, today: date, soon_years: int) -> Select:
    return _apply_filters(
        select(Wine.id).outerjoin(_stock, _stock.c.wine_id == Wine.id), f, today, soon_years
    )


def search_wines(
    session: Session,
    filters: WineFilters,
    *,
    sort: str = "producer",
    limit: int | None = 50,  # None: every match (the Cellar page shows them all)
    offset: int = 0,
    today: date,
    soon_years: int = DEFAULT_SOON_YEARS,
) -> tuple[list[dict[str, Any]], int]:
    base = _matching_ids(filters, today, soon_years)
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


def wine_items(
    session: Session, wine_ids: Sequence[int], *, today: date, soon_years: int = DEFAULT_SOON_YEARS
) -> list[dict[str, Any]]:
    """These wines as search_wines() lists them, in the order given."""
    rows = session.execute(
        select(Wine, _bottles, _value)
        .outerjoin(_stock, _stock.c.wine_id == Wine.id)
        .where(Wine.id.in_(wine_ids))
        .options(selectinload(Wine.varietals), selectinload(Wine.lots))
    ).all()
    items = {w.id: _item(w, bottles, value, today, soon_years) for w, bottles, value in rows}
    return [items[i] for i in wine_ids if i in items]


def totals(
    session: Session, filters: WineFilters, *, today: date, soon_years: int = DEFAULT_SOON_YEARS
) -> dict[str, int]:
    """Wines, bottles, value and bottles not found, over every wine the filters match."""
    ids = _matching_ids(filters, today, soon_years).scalar_subquery()
    wines, bottles, value = session.execute(
        select(
            func.count(), func.coalesce(func.sum(_bottles), 0), func.coalesce(func.sum(_value), 0)
        )
        .select_from(Wine)
        .outerjoin(_stock, _stock.c.wine_id == Wine.id)
        .where(Wine.id.in_(ids))
    ).one()
    not_found = session.scalar(
        select(func.coalesce(func.sum(BottleLot.unaccounted_qty), 0)).where(
            BottleLot.wine_id.in_(ids)
        )
    )
    return {
        "wines": wines,
        "bottles": bottles,
        "value_cents": value,
        "bottles_not_found": not_found,
    }


def facet_counts(
    session: Session, filters: WineFilters, *, today: date, soon_years: int = DEFAULT_SOON_YEARS
) -> dict[str, Any]:
    """How many wines each filter choice would show: counted with every other
    filter applied but not that group's own (so choices within a group don't
    hide each other)."""

    def ids_without(**cleared: Any):
        return _matching_ids(replace(filters, **cleared), today, soon_years).scalar_subquery()

    type_ids = ids_without(types=())
    types = dict(
        session.execute(
            select(Wine.wine_type, func.count())
            .where(Wine.id.in_(type_ids))
            .group_by(Wine.wine_type)
        ).all()
    )

    window_ids = ids_without(drink_statuses=())
    statuses = list(DrinkStatus)
    window_counts = session.execute(
        select(
            *(func.count().filter(drink_status_condition(s, today, soon_years)) for s in statuses)
        ).where(Wine.id.in_(window_ids))
    ).one()

    unit_ids = ids_without(storage_unit_id=None)
    units = session.execute(
        select(StorageUnit.id, StorageUnit.name, func.count(func.distinct(BottleLot.wine_id)))
        .join(BottleLot, BottleLot.storage_unit_id == StorageUnit.id)
        .where(BottleLot.quantity > 0, BottleLot.wine_id.in_(unit_ids))
        .group_by(StorageUnit.id)
        .order_by(StorageUnit.name.collate("NOCASE"))
    ).all()

    country_ids = ids_without(country=None, region=None)
    countries = session.execute(
        select(Wine.country, func.count())
        .where(Wine.id.in_(country_ids), Wine.country.is_not(None))
        .group_by(Wine.country)
        .order_by(Wine.country.collate("NOCASE"))
    ).all()

    regions = []
    if filters.country:  # regions only make sense within a country
        region_ids = ids_without(region=None)
        regions = session.execute(
            select(Wine.region, func.count())
            .where(Wine.id.in_(region_ids), Wine.region.is_not(None))
            .group_by(Wine.region)
            .order_by(Wine.region.collate("NOCASE"))
        ).all()

    grape_ids = ids_without(varietal_id=None)
    grapes = session.execute(
        select(Varietal.id, Varietal.name, func.count(func.distinct(WineVarietal.wine_id)))
        .join(WineVarietal, WineVarietal.varietal_id == Varietal.id)
        .where(WineVarietal.wine_id.in_(grape_ids))
        .group_by(Varietal.id)
        .order_by(Varietal.name.collate("NOCASE"))
    ).all()

    flagged = session.scalar(
        select(func.count()).where(
            Wine.id.in_(ids_without(flagged=False)), Wine.follow_up_at.is_not(None)
        )
    )

    return {
        "flagged": flagged or 0,
        "types": {t.value: types.get(t, 0) for t in WineType},
        "drink_statuses": {s.value: n for s, n in zip(statuses, window_counts, strict=True)},
        "storage_units": [{"id": i, "name": name, "count": n} for i, name, n in units],
        "countries": [{"name": name, "count": n} for name, n in countries],
        "regions": [{"name": name, "count": n} for name, n in regions],
        "varietals": [{"id": i, "name": name, "count": n} for i, name, n in grapes],
    }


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
        "follow_up_at": wine.follow_up_at,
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
