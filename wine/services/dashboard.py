"""Cellar overview: totals, breakdowns, drink-window alerts, recent activity."""

from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from wine.models import BottleLot, StorageUnit, TastingEvent, Wine, WineType
from wine.services.captures import inbox_bottles
from wine.services.drink_window import DEFAULT_SOON_YEARS, DrinkStatus
from wine.services.inventory import WineFilters, search_wines

ALERT_LIMIT = 10
RECENT_LIMIT = 10


def _totals(session: Session) -> dict[str, int]:
    bottles, value, unpriced, not_found = session.execute(
        select(
            func.coalesce(func.sum(BottleLot.quantity), 0),
            func.coalesce(
                func.sum(BottleLot.quantity * func.coalesce(BottleLot.purchase_price_cents, 0)), 0
            ),
            func.coalesce(
                func.sum(BottleLot.quantity).filter(BottleLot.purchase_price_cents.is_(None)), 0
            ),
            func.coalesce(func.sum(BottleLot.unaccounted_qty), 0),
        )
    ).one()
    wines_in_stock = session.scalar(
        select(func.count()).select_from(
            select(BottleLot.wine_id)
            .group_by(BottleLot.wine_id)
            .having(func.sum(BottleLot.quantity) > 0)
            .subquery()
        )
    )
    return {
        "bottles": bottles,
        "value_cents": value,
        "unpriced_bottles": unpriced,  # so the UI can say "value excludes N bottles"
        "wines_in_stock": wines_in_stock or 0,
        "inbox_bottles": inbox_bottles(session),  # captured, not yet processed
        "not_found_bottles": not_found,  # missing in a stock count, still looked for
    }


def by_type(session: Session) -> list[dict[str, Any]]:
    rows = session.execute(
        select(Wine.wine_type, func.sum(BottleLot.quantity), func.count(func.distinct(Wine.id)))
        .join(BottleLot, BottleLot.wine_id == Wine.id)
        .where(BottleLot.quantity > 0)
        .group_by(Wine.wine_type)
    )
    found = {wine_type: (bottles, wines) for wine_type, bottles, wines in rows}
    # Fixed order (red, white, rosé, ...), only types actually in the cellar.
    return [
        {"wine_type": t.value, "bottles": found[t][0], "wines": found[t][1]}
        for t in WineType
        if t in found
    ]


def by_country(session: Session) -> list[dict[str, Any]]:
    """Bottles in stock per country, most first (ties by name)."""
    bottles = func.sum(BottleLot.quantity)
    rows = session.execute(
        select(Wine.country, bottles)
        .join(BottleLot, BottleLot.wine_id == Wine.id)
        .where(BottleLot.quantity > 0)
        .group_by(Wine.country)
        .order_by(bottles.desc(), Wine.country.collate("NOCASE"))
    )
    return [{"country": country, "bottles": n} for country, n in rows]


def _by_storage_unit(session: Session) -> list[dict[str, Any]]:
    rows = session.execute(
        select(
            BottleLot.storage_unit_id,
            func.sum(BottleLot.quantity),
            func.count().filter(BottleLot.quantity > 0),
        ).group_by(BottleLot.storage_unit_id)
    )
    found = {unit_id: (bottles, lots) for unit_id, bottles, lots in rows}
    units = session.scalars(select(StorageUnit).order_by(StorageUnit.name))
    # Every unit, including empty ones, so the dashboard shows free space too.
    result = [
        {
            "storage_unit": unit,
            "bottles": found.get(unit.id, (0, 0))[0],
            "lots": found.get(unit.id, (0, 0))[1],
        }
        for unit in units
    ]
    unassigned = found.get(None, (0, 0))
    if unassigned[0]:
        result.append({"storage_unit": None, "bottles": unassigned[0], "lots": unassigned[1]})
    return result


def _alert(session: Session, status: DrinkStatus, today: date, soon_years: int) -> dict[str, Any]:
    items, total = search_wines(
        session,
        WineFilters(in_stock="true", drink_statuses=[status]),
        sort="drink_to",
        limit=ALERT_LIMIT,
        today=today,
        soon_years=soon_years,
    )
    return {"items": items, "total": total}


def _recent_lots(session: Session) -> list[BottleLot]:
    return list(
        session.scalars(
            select(BottleLot)
            .options(joinedload(BottleLot.wine))
            .order_by(BottleLot.added_at.desc(), BottleLot.id.desc())
            .limit(RECENT_LIMIT)
        )
    )


def _recent_tastings(session: Session) -> list[TastingEvent]:
    return list(
        session.scalars(
            select(TastingEvent)
            .options(joinedload(TastingEvent.wine))
            .order_by(TastingEvent.date.desc().nulls_last(), TastingEvent.id.desc())
            .limit(RECENT_LIMIT)
        )
    )


def dashboard(
    session: Session, today: date, soon_years: int = DEFAULT_SOON_YEARS
) -> dict[str, Any]:
    return {
        "totals": _totals(session),
        "by_type": by_type(session),
        "by_storage_unit": _by_storage_unit(session),
        "drink_soon": _alert(session, DrinkStatus.DRINK_SOON, today, soon_years),
        "past_window": _alert(session, DrinkStatus.PAST, today, soon_years),
        "recent_lots": _recent_lots(session),
        "recent_tastings": _recent_tastings(session),
    }
