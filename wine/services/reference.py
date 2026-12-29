"""CRUD for the user-managed name lists: varietals, storage units and countries."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from wine.exceptions import ConflictError, NotFoundError
from wine.models import BottleLot, Capture, Country, StorageUnit, Varietal, Wine, WineVarietal
from wine.models.reference import normalize_name
from wine.services.search import contains

Usage = dict[str, int]


def _varietal_usage(session: Session, ids: list[int]) -> dict[int, Usage]:
    rows = session.execute(
        select(WineVarietal.varietal_id, func.count())
        .where(WineVarietal.varietal_id.in_(ids))
        .group_by(WineVarietal.varietal_id)
    )
    counts = {vid: n for vid, n in rows}
    return {i: {"wine_count": counts.get(i, 0)} for i in ids}


def _storage_usage(session: Session, ids: list[int]) -> dict[int, Usage]:
    rows = session.execute(
        select(
            BottleLot.storage_unit_id, func.count(), func.coalesce(func.sum(BottleLot.quantity), 0)
        )
        .where(BottleLot.storage_unit_id.in_(ids))
        .group_by(BottleLot.storage_unit_id)
    )
    found = {sid: (lots, bottles) for sid, lots, bottles in rows}
    inbox = dict(
        session.execute(
            select(Capture.storage_unit_id, func.sum(Capture.quantity))
            .where(Capture.storage_unit_id.in_(ids))
            .group_by(Capture.storage_unit_id)
        ).all()
    )
    return {
        i: {
            "lot_count": found.get(i, (0, 0))[0],
            "bottle_count": found.get(i, (0, 0))[1],
            "inbox_bottle_count": inbox.get(i, 0),
        }
        for i in ids
    }


def _country_usage(session: Session, ids: list[int]) -> dict[int, Usage]:
    # Wines hold the country's name, not its id (wine/models/reference.py).
    rows = session.execute(
        select(Country.id, func.count(Wine.id))
        .join(Wine, Wine.country == Country.name)
        .where(Country.id.in_(ids))
        .group_by(Country.id)
    )
    counts = {cid: n for cid, n in rows}
    return {i: {"wine_count": counts.get(i, 0)} for i in ids}


def _rename_country_on_wines(session: Session, old: str, new: str) -> None:
    session.execute(update(Wine).where(Wine.country == old).values(country=new))


@dataclass(frozen=True)
class NamedKind:
    model: type[Varietal] | type[StorageUnit] | type[Country]
    label: str  # for messages: "varietal", "storage unit"
    usage: Callable[[Session, list[int]], dict[int, Usage]]
    in_use_key: str  # usage field that blocks deletion when > 0
    in_use_noun: str  # "wine", "lot"
    # Called before a rename commits, with the old and new names, for things
    # that hold the name itself rather than the id.
    on_rename: Callable[[Session, str, str], None] | None = None


VARIETALS = NamedKind(Varietal, "varietal", _varietal_usage, "wine_count", "wine")
STORAGE_UNITS = NamedKind(StorageUnit, "storage unit", _storage_usage, "lot_count", "lot")
COUNTRIES = NamedKind(
    Country, "country", _country_usage, "wine_count", "wine", _rename_country_on_wines
)


def _with_usage(session: Session, kind: NamedKind, objs: list[Any]) -> list[dict[str, Any]]:
    usage = kind.usage(session, [o.id for o in objs]) if objs else {}
    return [{"id": o.id, "name": o.name, **usage[o.id]} for o in objs]


def _get_or_404(session: Session, kind: NamedKind, id_: int):
    obj = session.get(kind.model, id_)
    if obj is None:
        raise NotFoundError(kind.label, id_)
    return obj


def _check_unique(session: Session, kind: NamedKind, name: str, exclude_id: int | None) -> None:
    """Case-insensitive across all of Unicode.

    The DB's NOCASE unique constraint only folds ASCII, so "GRÜNER VELTLINER"
    would slip past "Grüner Veltliner" without this. Lists are small (tens to
    hundreds of rows), so comparing in Python is cheap.
    """
    folded = name.casefold()
    for other_id, other_name in session.execute(select(kind.model.id, kind.model.name)):
        if other_id != exclude_id and other_name.casefold() == folded:
            raise ConflictError(
                f"A {kind.label} named {other_name!r} already exists.",
                {"existing_id": other_id},
            )


def _commit_or_conflict(session: Session, kind: NamedKind, name: str) -> None:
    try:
        session.commit()
    except IntegrityError:
        # Lost a race with a concurrent insert of the same name.
        session.rollback()
        raise ConflictError(f"A {kind.label} named {name!r} already exists.") from None


def list_named(
    session: Session, kind: NamedKind, *, q: str | None, limit: int, offset: int
) -> tuple[list[dict[str, Any]], int]:
    stmt = select(kind.model)
    if q and q.strip():
        stmt = stmt.where(contains([kind.model.name], q))
    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    objs = session.scalars(
        stmt.order_by(kind.model.name, kind.model.id).limit(limit).offset(offset)
    )
    return _with_usage(session, kind, list(objs)), total


def get_named(session: Session, kind: NamedKind, id_: int) -> dict[str, Any]:
    return _with_usage(session, kind, [_get_or_404(session, kind, id_)])[0]


def create_named(session: Session, kind: NamedKind, name: str) -> dict[str, Any]:
    name = normalize_name(name)
    _check_unique(session, kind, name, exclude_id=None)
    obj = kind.model(name=name)
    session.add(obj)
    _commit_or_conflict(session, kind, name)
    return _with_usage(session, kind, [obj])[0]


def rename_named(session: Session, kind: NamedKind, id_: int, name: str) -> dict[str, Any]:
    obj = _get_or_404(session, kind, id_)
    name = normalize_name(name)
    _check_unique(session, kind, name, exclude_id=id_)
    if kind.on_rename and name != obj.name:
        kind.on_rename(session, obj.name, name)
    obj.name = name
    _commit_or_conflict(session, kind, name)
    return _with_usage(session, kind, [obj])[0]


def delete_named(session: Session, kind: NamedKind, id_: int) -> None:
    obj = _get_or_404(session, kind, id_)
    in_use = kind.usage(session, [id_])[id_][kind.in_use_key]
    if in_use:
        noun = kind.in_use_noun + ("" if in_use == 1 else "s")
        raise ConflictError(
            f"{obj.name!r} is used by {in_use} {noun} and can't be deleted.",
            {kind.in_use_key: in_use},
        )
    session.delete(obj)
    try:
        session.commit()
    except IntegrityError:
        # Something started using it between the check and the delete.
        session.rollback()
        raise ConflictError(f"{obj.name!r} is in use and can't be deleted.") from None


def varietals_by_name(session: Session, names: list[str]) -> list[Varietal]:
    """The grapes with these names, in order, adding (not committing) unknown ones.

    Matching ignores case like the uniqueness rule above, so "grüner veltliner"
    picks up the existing "Grüner Veltliner" instead of making a second one.
    """
    known = {v.name.casefold(): v for v in session.scalars(select(Varietal))}
    result = []
    for raw in names:
        name = normalize_name(raw)
        varietal = known.get(name.casefold())
        if varietal is None:
            varietal = known[name.casefold()] = Varietal(name=name)
            session.add(varietal)
        result.append(varietal)
    session.flush()  # new ones get ids for the blend
    return result
