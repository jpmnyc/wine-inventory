"""Finding and merging wines entered twice under different spellings.

Two kinds of suggestion:

- **Wines**: same vintage (NV with NV) and bottle size (a magnum isn't a
  second entry of the 750 ml: size lives on the wine, not the lot, so merging
  them would lose it), producer and wine name alike after
  `normalize` (or within a typo of each other). Merging moves every lot (with
  its location) and tasting onto the wine kept, fills that wine's blank
  details from the others, and deletes them. Groups someone has said are
  different wines (`NotDuplicate`) aren't suggested again.
- **Producer spellings**: producer names that are the same after `normalize`
  but typed differently ("Ch. Margaux", "Château Margaux"); fixing one renames
  every wine to the chosen spelling.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from itertools import combinations
from pathlib import Path

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, selectinload

from wine.db import fold
from wine.exceptions import ConflictError, NotFoundError
from wine.models import BottleLot, NotDuplicate, TastingEvent, Wine, WineVarietal
from wine.services.photos import delete_photo_file
from wine.validation import ValidationError

# Spelled-out forms of common abbreviations, and words that don't tell wines
# apart ("Ridge" and "Ridge Vineyards" are one producer).
ABBREVIATIONS = {
    "ch": "chateau",
    "chat": "chateau",
    "cht": "chateau",
    "dom": "domaine",
    "st": "saint",
    "ste": "sainte",
    "mt": "mount",
    "mtn": "mountain",
}
FILLER = frozenset(
    {
        "the",
        "and",
        "winery",
        "wines",
        "wine",
        "vineyard",
        "vineyards",
        "estate",
        "estates",
        "cellar",
        "cellars",
        "family",
    }
)
# Below this SequenceMatcher ratio two normalized names aren't a typo apart.
TYPO_RATIO = 0.85
# Filled from a merged wine when the kept one has none.
FILLABLE = (
    "wine_name",
    "region",
    "abv",
    "drink_from_year",
    "drink_to_year",
    "barcode",
    "follow_up_at",  # flagged if any of them was
)


def normalize(value: str | None) -> str:
    """ "Ch. d'Yquem" -> "chateau d yquem": folded, punctuation gone,
    abbreviations spelled out, filler words dropped."""
    words = "".join(c if c.isalnum() else " " for c in fold(value or "")).split()
    words = [ABBREVIATIONS.get(w, w) for w in words]
    return " ".join(w for w in words if w not in FILLER)


def _alike(a: str, b: str) -> bool:
    """Two normalized names that are probably the same thing."""
    if a.replace(" ", "") == b.replace(" ", ""):
        return True
    if not a or not b:
        return False
    words_a, words_b = set(a.split()), set(b.split())
    if words_a <= words_b or words_b <= words_a:
        return True
    return SequenceMatcher(None, a, b).ratio() >= TYPO_RATIO


@dataclass
class DuplicateGroup:
    wines: list[Wine]
    bottles: dict[int, int] = field(default_factory=dict)
    tastings: dict[int, int] = field(default_factory=dict)

    @property
    def ids(self) -> list[int]:
        return [w.id for w in self.wines]

    @property
    def suggested_keep(self) -> int:
        """The one with the most history; the oldest on a tie."""
        return max(self.wines, key=lambda w: (self.bottles[w.id] + self.tastings[w.id], -w.id)).id


@dataclass
class SpellingGroup:
    spellings: list[tuple[str, int]]  # (producer as typed, number of wines), best first

    @property
    def names(self) -> list[str]:
        return [name for name, _ in self.spellings]


def _dismissed(session: Session) -> set[tuple[int, int]]:
    rows = session.execute(select(NotDuplicate.wine_id, NotDuplicate.other_wine_id))
    return {(a, b) for a, b in rows}


def _counts(session: Session, column, key) -> dict[int, int]:
    rows = session.execute(select(key, column).group_by(key))
    return defaultdict(int, {wine_id: n or 0 for wine_id, n in rows})


def find_duplicate_wines(session: Session) -> list[DuplicateGroup]:
    """Groups of wines that look like one wine entered more than once."""
    wines = list(session.scalars(select(Wine).order_by(Wine.id)))
    dismissed = _dismissed(session)
    same_kind: dict[tuple[int | None, int], list[Wine]] = defaultdict(list)
    for wine in wines:
        same_kind[wine.vintage, wine.volume_ml].append(wine)

    # Union-find over the "looks alike" pairs, so A~B and B~C make one group.
    parent = {w.id: w.id for w in wines}

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for same_vintage in same_kind.values():
        keys = {w.id: (normalize(w.producer), normalize(w.wine_name)) for w in same_vintage}
        # Wines whose producer looks alike, per wine without a name.
        unnamed: dict[int, list[int]] = defaultdict(list)
        for a, b in combinations(same_vintage, 2):
            if (a.id, b.id) in dismissed:
                continue
            (pa, na), (pb, nb) = keys[a.id], keys[b.id]
            if not _alike(pa, pb):
                continue
            if bool(na) != bool(nb):
                unnamed[a.id if not na else b.id].append(b.id if not na else a.id)
            elif _alike(na, nb):
                parent[root(b.id)] = root(a.id)
        # A wine with no name may just not have had it typed ("Quintessa" and
        # "Quintessa Red Wine"), but only joins a group when there's one it
        # could be: otherwise it would join two different wines together.
        for wine_id, named in unnamed.items():
            if len({root(i) for i in named}) == 1:
                parent[root(wine_id)] = root(named[0])

    members: dict[int, list[Wine]] = defaultdict(list)
    for wine in wines:
        members[root(wine.id)].append(wine)
    found = [group for group in members.values() if len(group) > 1]
    if not found:
        return []

    bottles = _counts(session, func.sum(BottleLot.quantity), BottleLot.wine_id)
    tastings = _counts(session, func.count(TastingEvent.id), TastingEvent.wine_id)
    groups = [
        DuplicateGroup(
            wines=group,
            bottles={w.id: bottles[w.id] for w in group},
            tastings={w.id: tastings[w.id] for w in group},
        )
        for group in found
    ]
    groups.sort(key=lambda g: (fold(g.wines[0].producer), g.wines[0].vintage or 0))
    return groups


def _most_used_then_fullest(spelling: tuple[str, int]) -> tuple:
    """Offered first: the most used, then the fullest ("Château Margaux" over
    "Ch. Margaux", "Ridge Vineyards" over "Ridge")."""
    name, n = spelling
    return (-n, -len(name), fold(name))


def find_producer_spellings(session: Session) -> list[SpellingGroup]:
    """Producers typed more than one way."""
    rows = session.execute(
        select(Wine.producer, func.count()).group_by(Wine.producer).order_by(Wine.producer)
    )
    by_key: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for producer, n in rows:
        by_key[normalize(producer).replace(" ", "")].append((producer, n))
    groups = [
        SpellingGroup(sorted(spellings, key=_most_used_then_fullest))
        for spellings in by_key.values()
        if len(spellings) > 1
    ]
    return sorted(groups, key=lambda g: fold(g.spellings[0][0]))


# --- actions ----------------------------------------------------------------------------


def _wines(session: Session, ids: list[int]) -> list[Wine]:
    found = {
        w.id: w
        for w in session.scalars(
            select(Wine).where(Wine.id.in_(ids)).options(selectinload(Wine.varietals))
        )
    }
    for wine_id in ids:
        if wine_id not in found:
            raise NotFoundError("wine", wine_id)
    return [found[i] for i in ids]


def merge_wines(
    session: Session, keep_id: int, merge_ids: list[int], data_dir: Path | None = None
) -> Wine:
    """Move every lot and tasting of `merge_ids` onto `keep_id`, then delete them.

    The kept wine keeps its own details; blank ones are filled from the merged
    wines (in the order given), notes are added together, and its label photo
    and grapes come from the first merged wine that has them if it has none.
    """
    merge_ids = [i for i in dict.fromkeys(merge_ids) if i != keep_id]
    if not merge_ids:
        raise ValidationError("merge", "choose at least one other wine to merge")
    keep, *others = _wines(session, [keep_id, *merge_ids])

    for other in others:
        for name in FILLABLE:
            if getattr(keep, name) is None and getattr(other, name) is not None:
                setattr(keep, name, getattr(other, name))
        if other.notes and other.notes != keep.notes:
            keep.notes = f"{keep.notes}\n\n{other.notes}" if keep.notes else other.notes
        if keep.label_photo_path is None and other.label_photo_path is not None:
            keep.label_photo_path, other.label_photo_path = other.label_photo_path, None
        if not keep.varietals and other.varietals:
            keep.varietals = [
                WineVarietal(varietal_id=wv.varietal_id, percentage=wv.percentage, position=i)
                for i, wv in enumerate(other.varietals)
            ]
    session.flush()

    # A tasting's lot must belong to the tasting's wine (a composite foreign
    # key, checked per statement), so lots and tastings can't move one after
    # the other directly: unhook the tastings from their lots, move both,
    # then hook them back up.
    hooked = session.execute(
        select(TastingEvent.id, TastingEvent.bottle_lot_id).where(
            TastingEvent.wine_id.in_(merge_ids), TastingEvent.bottle_lot_id.is_not(None)
        )
    ).all()
    session.execute(
        update(TastingEvent)
        .where(TastingEvent.wine_id.in_(merge_ids))
        .values(wine_id=keep_id, bottle_lot_id=None)
    )
    session.execute(
        update(BottleLot).where(BottleLot.wine_id.in_(merge_ids)).values(wine_id=keep_id)
    )
    for tasting_id, lot_id in hooked:
        session.execute(
            update(TastingEvent).where(TastingEvent.id == tasting_id).values(bottle_lot_id=lot_id)
        )

    photos = [other.label_photo_path for other in others if other.label_photo_path]
    for other in others:
        session.delete(other)
    session.commit()
    session.expire_all()  # lots and tastings moved behind the ORM's back
    if data_dir is not None:
        for photo in photos:
            delete_photo_file(data_dir, photo)
    return session.get(Wine, keep_id)


def mark_not_duplicates(session: Session, wine_ids: list[int]) -> None:
    """These wines are different: don't suggest any two of them again."""
    ids = sorted(w.id for w in _wines(session, list(dict.fromkeys(wine_ids))))
    if len(ids) < 2:
        raise ValidationError("wines", "choose at least two wines")
    dismissed = _dismissed(session)
    for pair in combinations(ids, 2):
        if pair not in dismissed:
            session.add(NotDuplicate(wine_id=pair[0], other_wine_id=pair[1]))
    session.commit()


def rename_producer(session: Session, spellings: list[str], producer: str) -> int:
    """Every wine whose producer is one of `spellings` gets `producer`.
    Returns how many wines changed."""
    if not spellings:
        raise ValidationError("spellings", "choose the spellings to replace")
    changed = 0
    for wine in session.scalars(select(Wine).where(Wine.producer.in_(spellings))):
        if wine.producer != producer:
            wine.producer = producer  # validated (trimmed, not blank) by the model
            changed += 1
    if not changed:
        raise ConflictError("Nothing to change: those wines already use that spelling.")
    session.commit()
    return changed
