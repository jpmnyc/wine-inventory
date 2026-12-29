"""Create, read, update, delete catalog wines and their grape blends."""

from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from wine.db import fold
from wine.exceptions import ConflictError, NotFoundError
from wine.models import BottleLot, TastingEvent, Varietal, Wine, WineVarietal
from wine.services.countries import aliases_by_country, countries_for_picking, resolve_country
from wine.services.drink_window import DEFAULT_SOON_YEARS, drink_status
from wine.services.photos import delete_photo_file, photo_url
from wine.services.search import equals_folded
from wine.validation import ValidationError

# Fields a client may set directly. Photos (task 5.1) have their own endpoints.
EDITABLE_FIELDS = frozenset(
    {
        "producer",
        "wine_name",
        "vintage",
        "wine_type",
        "region",
        "country",
        "abv",
        "volume_ml",
        "drink_from_year",
        "drink_to_year",
        "barcode",
        "notes",
    }
)


class BlendItem(Protocol):
    varietal_id: int
    percentage: float | None


def _load(session: Session, wine_id: int) -> Wine:
    wine = session.scalar(
        select(Wine)
        .where(Wine.id == wine_id)
        .options(
            selectinload(Wine.varietals),
            selectinload(Wine.lots),
            selectinload(Wine.tastings),
        )
    )
    if wine is None:
        raise NotFoundError("wine", wine_id)
    return wine


def _build_blend(session: Session, items: Sequence[BlendItem]) -> list[WineVarietal]:
    ids = [item.varietal_id for item in items]
    known = {v.id: v for v in session.scalars(select(Varietal).where(Varietal.id.in_(ids)))}
    blend = []
    for position, item in enumerate(items):
        varietal = known.get(item.varietal_id)
        if varietal is None:
            raise ValidationError(f"varietals.{position}.varietal_id", "unknown varietal")
        blend.append(WineVarietal(varietal=varietal, percentage=item.percentage, position=position))
    return blend


def _apply(session: Session, wine: Wine, fields: dict[str, Any]) -> None:
    unknown = set(fields) - EDITABLE_FIELDS
    if unknown:
        raise ValidationError(sorted(unknown)[0], "is not an editable field")
    if fields.get("country") is not None:  # None: the model's "is required"
        fields = {**fields, "country": resolve_country(session, fields["country"])}
    for name, value in fields.items():
        setattr(wine, name, value)


def get_wine(session: Session, wine_id: int) -> Wine:
    return _load(session, wine_id)


def build_wine(
    session: Session, fields: dict[str, Any], blend: Sequence[BlendItem] | None = None
) -> Wine:
    """A new wine added to the session but not committed (shared with Inbox processing)."""
    for name in ("producer", "country"):  # a clear 400, not a NOT NULL failure at commit
        if fields.get(name) is None:
            raise ValidationError(name, "is required")
    wine = Wine()
    _apply(session, wine, fields)
    wine.varietals = _build_blend(session, blend or [])
    session.add(wine)
    return wine


def create_wine(
    session: Session, fields: dict[str, Any], blend: Sequence[BlendItem] | None = None
) -> Wine:
    wine = build_wine(session, fields, blend)
    session.commit()
    return _load(session, wine.id)


def update_wine(
    session: Session,
    wine_id: int,
    fields: dict[str, Any],
    blend: Sequence[BlendItem] | None = None,
) -> Wine:
    """Change only `fields` given; `blend=None` keeps the blend, [] clears it."""
    wine = _load(session, wine_id)
    _apply(session, wine, fields)
    if blend is not None:
        wine.varietals = _build_blend(session, blend)
    session.commit()
    session.expire(wine)  # pick up updated_at and re-sorted relationships
    return _load(session, wine_id)


def set_follow_up(session: Session, wine_id: int, flagged: bool) -> Wine:
    """Flag a wine to come back to, or clear the flag. Flagging again keeps the first date."""
    wine = _load(session, wine_id)
    if not flagged:
        wine.follow_up_at = None
    elif wine.follow_up_at is None:
        wine.follow_up_at = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
    session.commit()
    return wine


def delete_wine(session: Session, wine_id: int, data_dir: Path | None = None) -> None:
    """Delete a wine with no history; its label photo file goes too (if data_dir given)."""
    wine = _load(session, wine_id)
    lots = session.scalar(select(func.count()).where(BottleLot.wine_id == wine_id)) or 0
    tastings = session.scalar(select(func.count()).where(TastingEvent.wine_id == wine_id)) or 0
    if lots or tastings:
        raise ConflictError(
            "This wine has bottle lots or tastings and can't be deleted. "
            "Delete those first, or keep the wine for its history.",
            {"lot_count": lots, "tasting_count": tastings},
        )
    photo = wine.label_photo_path
    session.delete(wine)
    session.commit()
    if data_dir is not None:
        delete_photo_file(data_dir, photo)


def wine_detail(wine: Wine, today: date, soon_years: int = DEFAULT_SOON_YEARS) -> dict[str, Any]:
    """Everything the wine detail view needs, with derived values."""
    data = {name: getattr(wine, name) for name in EDITABLE_FIELDS}
    data.update(
        id=wine.id,
        wine_type=wine.wine_type.value,
        created_at=wine.created_at,
        updated_at=wine.updated_at,
        follow_up_at=wine.follow_up_at,
        drink_status=drink_status(
            wine.drink_from_year, wine.drink_to_year, today, soon_years
        ).value,
        bottles_on_hand=sum(lot.quantity for lot in wine.lots),
        bottles_not_found=sum(lot.unaccounted_qty for lot in wine.lots),
        varietals=[
            {"varietal_id": wv.varietal_id, "name": wv.varietal.name, "percentage": wv.percentage}
            for wv in wine.varietals
        ],
        label_photo_url=photo_url(wine.label_photo_path),
        lots=wine.lots,
        tastings=[tasting_detail(t) for t in wine.tastings],
    )
    return data


def find_similar(
    session: Session, producer: str, vintage: int | None, exclude_id: int | None = None
) -> list[Wine]:
    """Wines that may be the one being added: same producer (ignoring case and
    accents) and same vintage (NV matches NV)."""
    stmt = select(Wine).where(equals_folded(Wine.producer, producer))
    stmt = stmt.where(Wine.vintage.is_(None) if vintage is None else Wine.vintage == vintage)
    if exclude_id is not None:
        stmt = stmt.where(Wine.id != exclude_id)
    return list(session.scalars(stmt.order_by(Wine.wine_name, Wine.id)))


def form_suggestions(session: Session) -> dict[str, Any]:
    """Values already used, offered as you type so spellings stay consistent.

    Regions come with the countries they've been used with, keyed by the
    folded country name, so the form can offer only that country's regions;
    wine names likewise with their producers.
    """

    def used(column) -> list[str]:
        rows = session.scalars(
            select(column).where(column.is_not(None)).distinct().order_by(column.collate("NOCASE"))
        )
        return list(rows)

    regions_by_country: dict[str, list[str]] = {}
    pairs = session.execute(
        select(Wine.country, Wine.region)
        .where(Wine.country.is_not(None), Wine.region.is_not(None))
        .distinct()
        .order_by(Wine.region.collate("NOCASE"))
    )
    for country, region in pairs:
        regions = regions_by_country.setdefault(fold(country), [])
        if region not in regions:
            regions.append(region)

    names_by_producer: dict[str, list[str]] = {}
    pairs = session.execute(
        select(Wine.producer, Wine.wine_name)
        .where(Wine.wine_name.is_not(None))
        .distinct()
        .order_by(Wine.wine_name.collate("NOCASE"))
    )
    for producer, name in pairs:
        names = names_by_producer.setdefault(fold(producer), [])
        if name not in names:
            names.append(name)

    return {
        "producers": used(Wine.producer),
        "countries": countries_for_picking(session),
        "country_aliases": aliases_by_country(),
        "regions_by_country": regions_by_country,
        "names_by_producer": names_by_producer,
        "sources": used(BottleLot.purchase_source),
        "varietals": used(Varietal.name),
    }


def tasting_detail(t: TastingEvent) -> dict[str, Any]:
    return {
        "id": t.id,
        "date": t.date,
        "rating": t.rating,
        "notes": t.notes,
        "bottle_lot_id": t.bottle_lot_id,
        "photo_url": photo_url(t.photo_path),
    }
