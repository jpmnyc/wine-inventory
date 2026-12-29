"""Possible duplicates: finding and merging wines entered twice (task 11.1)."""

import html
from datetime import datetime

import pytest
from sqlalchemy import select

from wine.backup import load_manifest
from wine.models import (
    BottleLot,
    NotDuplicate,
    StorageUnit,
    TastingEvent,
    Varietal,
    Wine,
    WineVarietal,
)
from wine.services import duplicates as svc
from wine.validation import ValidationError

HTMX = {"HX-Request": "true", "X-Requested-With": "XMLHttpRequest"}
PHOTO_A, PHOTO_B = "a" * 32 + ".jpg", "b" * 32 + ".jpg"


def wine(session, producer, name=None, vintage=2020, **extra):
    w = Wine(
        producer=producer, wine_name=name, vintage=vintage, wine_type="red", country="France",
        **extra,
    )  # fmt: skip
    session.add(w)
    session.flush()
    return w


def groups(session):
    return [sorted(g.ids) for g in svc.find_duplicate_wines(session)]


@pytest.mark.parametrize(
    ("raw", "normal"),
    [
        ("Ch. d'Yquem", "chateau d yquem"),
        ("CHÂTEAU  Margaux", "chateau margaux"),
        ("Ridge Vineyards", "ridge"),
        ("Dom. de la Romanée-Conti", "domaine de la romanee conti"),
        ("St. Supéry Estate Winery", "saint supery"),
        (None, ""),
    ],
)
def test_normalize(raw, normal):
    assert svc.normalize(raw) == normal


def test_finds_spelling_variants_of_the_same_vintage(session):
    a = wine(session, "Château Margaux", "Grand Vin")
    b = wine(session, "Ch. Margaux", "Grand  vin")
    c = wine(session, "Chateau Margaux", None, vintage=2019)  # no name typed: may be this one
    wine(session, "Château Margaux", "Grand Vin", vintage=2019)
    wine(session, "Château Margaux", "Pavillon Rouge")  # another wine
    wine(session, "Château Margaux", None)  # could be Grand Vin or Pavillon Rouge: left alone
    d = wine(session, "Ridge", "Monte Bello")
    e = wine(session, "Ridge Vineyards", "Montebello")
    f = wine(session, "Quintesa", None, vintage=None)  # typo, NV
    g = wine(session, "Quintessa", "Red Wine", vintage=None)
    session.commit()
    assert sorted(groups(session)) == sorted(
        [[a.id, b.id], [c.id, c.id + 1], [d.id, e.id], [f.id, g.id]]
    )


def test_different_bottle_sizes_are_not_duplicates(session):
    a = wine(session, "Ridge", "Geyserville")
    b = wine(session, "Ridge Vineyards", "Geyserville")
    wine(session, "Ridge", "Geyserville", volume_ml=1500)  # the magnum
    c = wine(session, "Ridge", None, volume_ml=375)  # only one half bottle it could be
    d = wine(session, "Ridge", "Geyserville", volume_ml=375)
    session.commit()
    assert sorted(groups(session)) == [[a.id, b.id], [c.id, d.id]]


def test_suggests_keeping_the_wine_with_the_most_history(session):
    a = wine(session, "Ridge", "Geyserville")
    b = wine(session, "Ridge Vineyards", "Geyserville")
    session.add(BottleLot(wine=b, quantity=3))
    session.commit()
    (group,) = svc.find_duplicate_wines(session)
    assert group.suggested_keep == b.id and group.bottles == {a.id: 0, b.id: 3}


def test_different_wines_are_not_suggested_again(session):
    a = wine(session, "Ridge", "Geyserville")
    b = wine(session, "Ridge", "Geyserville")
    c = wine(session, "Ridge", None)
    session.commit()
    svc.mark_not_duplicates(session, [a.id, b.id, c.id])
    assert groups(session) == []
    assert len(session.scalars(select(NotDuplicate)).all()) == 3
    svc.mark_not_duplicates(session, [b.id, a.id])  # again: no clash
    with pytest.raises(ValidationError):
        svc.mark_not_duplicates(session, [a.id])


def test_merge_moves_lots_and_tastings_and_fills_blanks(session, tmp_path):
    fridge = StorageUnit(name="SubZero")
    syrah = Varietal(name="Syrah")
    session.add_all([fridge, syrah])
    keep = wine(session, "Ridge", "Geyserville", notes="From the winery.")
    other = wine(
        session, "Ridge Vineyards", "Geyserville", region="Sonoma", abv=14.5,
        notes="Gift.", label_photo_path=PHOTO_B, follow_up_at=datetime(2026, 11, 1),
    )  # fmt: skip
    other.varietals = [WineVarietal(varietal=syrah, percentage=20)]
    keep_lot = BottleLot(wine=keep, quantity=1)
    moved_lot = BottleLot(wine=other, quantity=2, storage_unit=fridge, rack_number="4")
    session.add_all([keep_lot, moved_lot])
    session.flush()
    session.add_all(
        [
            TastingEvent(wine=other, bottle_lot=moved_lot, rating=4),
            TastingEvent(wine_id=other.id, notes="At a restaurant"),
        ]
    )
    session.commit()
    (tmp_path / "uploads").mkdir()

    merged = svc.merge_wines(session, keep.id, [other.id], tmp_path)

    assert session.get(Wine, other.id) is None
    assert (merged.producer, merged.region, merged.abv) == ("Ridge", "Sonoma", 14.5)
    assert merged.notes == "From the winery.\n\nGift."
    assert merged.label_photo_path == PHOTO_B
    assert merged.follow_up_at == datetime(2026, 11, 1)  # still flagged
    assert [(wv.varietal.name, wv.percentage) for wv in merged.varietals] == [("Syrah", 20)]
    lots = {lot.id: lot for lot in merged.lots}
    assert set(lots) == {keep_lot.id, moved_lot.id}
    assert (lots[moved_lot.id].storage_unit_id, lots[moved_lot.id].rack_number) == (fridge.id, "4")
    tastings = sorted(merged.tastings, key=lambda t: t.id)
    assert [t.bottle_lot_id for t in tastings] == [moved_lot.id, None]
    assert all(t.wine_id == keep.id for t in tastings)


def test_merge_keeps_the_kept_wines_details_and_deletes_unused_photos(session, tmp_path):
    keep = wine(session, "Ridge", "Geyserville", region="Dry Creek", label_photo_path=PHOTO_A)
    other = wine(session, "Ridge", "Geyserville", region="Sonoma", label_photo_path=PHOTO_B)
    session.commit()
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    (uploads / PHOTO_A).write_bytes(b"a")
    (uploads / PHOTO_B).write_bytes(b"b")
    merged = svc.merge_wines(session, keep.id, [other.id], tmp_path)
    assert (merged.region, merged.label_photo_path) == ("Dry Creek", PHOTO_A)
    assert (uploads / PHOTO_A).exists() and not (uploads / PHOTO_B).exists()


def test_merge_needs_another_wine(session):
    keep = wine(session, "Ridge")
    session.commit()
    with pytest.raises(ValidationError):
        svc.merge_wines(session, keep.id, [keep.id])


def test_producer_spellings_are_grouped_and_renamed(session):
    for producer in ("Château Margaux", "Château Margaux", "Ch. Margaux", "chateau margaux"):
        wine(session, producer, vintage=None)
    wine(session, "Ridge", vintage=None)
    session.commit()
    (group,) = svc.find_producer_spellings(session)
    assert group.spellings[0] == ("Château Margaux", 2)
    assert group.names[1:] == ["chateau margaux", "Ch. Margaux"]  # then the fullest
    assert svc.rename_producer(session, group.names, "Château Margaux") == 2
    assert svc.find_producer_spellings(session) == []


# --- the page -----------------------------------------------------------------------------


def text(resp):
    return html.unescape(resp.get_data(as_text=True))


def test_settings_links_to_the_page(auth_client, session):
    assert 'href="/duplicates"' in text(auth_client.get("/settings"))


def test_page_lists_groups_and_spellings(auth_client, session):
    a = wine(session, "Ridge", "Geyserville")
    b = wine(session, "Ridge Vineyards", "Geyserville")
    session.commit()
    body = text(auth_client.get("/duplicates"))
    assert f'name="keep" value="{a.id}"' in body and f'name="wine" value="{b.id}"' in body
    assert "Producer spellings" in body and 'value="Ridge Vineyards"' in body


def test_merge_from_the_page_backs_up_first(auth_client, session, migrated_app):
    a = wine(session, "Ridge", "Geyserville")
    b = wine(session, "Ridge Vineyards", "Geyserville")
    session.add(BottleLot(wine=b, quantity=2))
    session.commit()
    a_id, b_id = a.id, b.id
    resp = auth_client.post(
        "/duplicates/merge", data={"keep": a.id, "wine": [a.id, b.id]}, headers=HTMX
    )
    assert resp.status_code == 200
    body = text(resp)
    assert body.lstrip().startswith('<div id="duplicates"') and "Merged 1 wine into Ridge." in body
    session.expire_all()
    assert session.scalar(select(Wine).where(Wine.id == b_id)) is None
    assert session.get(Wine, a_id).lots[0].quantity == 2
    assert len(load_manifest(migrated_app.config["DATA_DIR"])["backups"]) == 1


def test_merge_without_a_second_wine_is_refused(auth_client, session):
    a = wine(session, "Ridge", "Geyserville")
    session.commit()
    resp = auth_client.post("/duplicates/merge", data={"keep": a.id, "wine": [a.id]}, headers=HTMX)
    assert resp.status_code == 422 and "Tick at least two wines" in text(resp)


def test_different_wines_from_the_page(auth_client, session):
    a = wine(session, "Ridge", "Geyserville")
    b = wine(session, "Ridge", "Geyserville")
    session.commit()
    resp = auth_client.post("/duplicates/different", data={"wine": [a.id, b.id]}, headers=HTMX)
    assert resp.status_code == 200 and "won't be suggested again" in text(resp)
    assert groups(session) == []


def test_fix_producer_spelling_from_the_page(auth_client, session):
    a = wine(session, "Ch. Margaux", vintage=2015)
    wine(session, "Château Margaux", vintage=2016)
    session.commit()
    resp = auth_client.post(
        "/duplicates/producer",
        data={"spelling": ["Ch. Margaux", "Château Margaux"], "producer": "Château Margaux"},
        headers=HTMX,
    )
    assert resp.status_code == 200 and "1 wine now use “Château Margaux”." in text(resp)
    session.expire_all()
    assert session.get(Wine, a.id).producer == "Château Margaux"
