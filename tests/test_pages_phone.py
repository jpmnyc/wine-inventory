"""Opened one on the phone (task 10.7): search → wine → Opened one → rating, Done or Undo."""

import html
import re
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from wine.models import BottleLot, StorageUnit, TastingEvent, Wine

YEAR = date.today().year
IPHONE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 19_1 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/19.1 Mobile/15E148 Safari/604.1"
)
MAC = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/19.1 Safari/605.1.15"
)
PHONE = {"User-Agent": IPHONE}
HTMX = {"HX-Request": "true", "X-Requested-With": "XMLHttpRequest", "User-Agent": IPHONE}


def text(resp):
    return re.sub(r"\s+", " ", html.unescape(resp.get_data(as_text=True)))


@pytest.fixture
def cellar(session):
    fridge, basement = StorageUnit(name="SubZero"), StorageUnit(name="Basement")
    ridge = Wine(
        producer="Ridge", wine_name="Geyserville", wine_type="red", vintage=2021, country="USA",
        drink_from_year=YEAR - 2, drink_to_year=YEAR + 9,
    )  # fmt: skip
    vajra = Wine(
        producer="G.D. Vajra", wine_name="Barolo Albe", wine_type="red", vintage=2019,
        country="Italy", drink_from_year=YEAR - 4, drink_to_year=YEAR,
    )  # fmt: skip
    muga = Wine(
        producer="Muga", wine_name="Rosado", wine_type="rose", vintage=2021, country="Spain"
    )
    session.add_all([fridge, basement, ridge, vajra, muga])
    session.flush()
    lots = {
        "ridge_fridge": BottleLot(wine=ridge, quantity=2, storage_unit=fridge, rack_number="3"),
        "ridge_basement": BottleLot(
            wine=ridge, quantity=4, storage_unit=basement, rack_number="A1"
        ),
        "vajra_lot": BottleLot(wine=vajra, quantity=1, storage_unit=fridge, rack_number="5"),
        "muga_lot": BottleLot(wine=muga, quantity=0, storage_unit=basement),
    }
    session.add_all(lots.values())
    session.commit()
    return {k: v.id for k, v in lots.items()} | {
        "ridge": ridge.id,
        "vajra": vajra.id,
        "muga": muga.id,
    }


def lot_qty(session, lot_id):
    session.expire_all()
    return session.get(BottleLot, lot_id).quantity


def open_one(api, wine_id, lot_id):
    resp = api.post(f"/opened/{wine_id}/lots/{lot_id}", headers=HTMX)
    assert resp.status_code == 204, resp.get_data(as_text=True)
    return resp.headers["HX-Redirect"]


# --- which home ------------------------------------------------------------------------------


def test_a_phone_gets_the_phone_home(api, cellar):
    body = text(api.get("/", headers=PHONE))
    assert 'id="pq"' in body and "Drink soon" in body
    assert 'class="table-wrap"' not in body
    assert 'href="/wines">The whole cellar, as a table' in body


def test_a_laptop_gets_the_cellar_table(api, cellar):
    body = text(api.get("/", headers={"User-Agent": MAC}))
    assert 'id="pq"' not in body and "Geyserville" in body
    assert 'id="results"' in body


def test_the_table_is_still_there_on_a_phone(api, cellar):
    assert 'id="results"' in text(api.get("/wines", headers=PHONE))


def test_bottom_bar_cellar_goes_home(api, cellar):
    body = text(api.get("/wines", headers=PHONE))
    assert '<a href="/" aria-current="page">Cellar</a>' in body


def test_drink_soon_and_recently_opened(api, session, cellar):
    body = text(api.get("/", headers=PHONE))
    soon = body.split('phone-section">Drink soon')[1]
    assert "Barolo Albe" in soon and "Geyserville" not in soon
    assert "Recently opened" not in body  # nothing opened yet

    open_one(api, cellar["ridge"], cellar["ridge_fridge"])
    session.add(TastingEvent(wine_id=cellar["vajra"], date=date.today() - timedelta(days=3)))
    session.commit()  # a tasting with no bottle taken isn't "opened"
    recent = text(api.get("/", headers=PHONE)).split("Recently opened")[1]
    assert "Geyserville" in recent and "Barolo" not in recent


def test_search(api, cellar):
    body = text(api.get("/?q=ridge", headers=HTMX))
    assert body.startswith('<div id="phone-results">')  # the fragment only
    assert "1 found" in body and "2 places" in body and "Drink soon" not in body
    body = text(api.get("/?q=albe", headers=HTMX))
    assert "SubZero · rack 5" in body
    assert "Nothing in the cellar matches “zzz”" in text(api.get("/?q=zzz", headers=HTMX))
    assert "Muga" not in text(api.get("/?q=muga", headers=HTMX))  # none left to open


# --- the three taps --------------------------------------------------------------------------


def test_three_taps_one_place(api, session, cellar):
    # 1. the wine: where it is, one big button straight to that lot
    wine = text(api.get(f"/opened/{cellar['vajra']}", headers=PHONE))
    assert "SubZero" in wine and "Rack 5" in wine
    assert f'hx-post="/opened/{cellar["vajra"]}/lots/{cellar["vajra_lot"]}">Opened one' in wine
    # 2. Opened one
    redirect = open_one(api, cellar["vajra"], cellar["vajra_lot"])
    tasting = session.scalars(select(TastingEvent)).one()
    assert redirect == f"/opened/tastings/{tasting.id}"
    assert (tasting.date, tasting.rating) == (date.today(), None)
    assert lot_qty(session, cellar["vajra_lot"]) == 0
    rate = text(api.get(redirect, headers=PHONE))
    assert "Opened G.D. Vajra Barolo Albe 2019" in rate
    assert "That was the last one in SubZero, rack 5." in rate
    # 3. Done, with nothing more: no rating
    resp = api.put(redirect, data={"rating": "", "notes": ""}, headers=HTMX)
    assert resp.status_code == 204 and resp.headers["HX-Redirect"] == "/"
    assert "Saved. You can rate it later." in text(api.get("/", headers=PHONE))


def test_rating_and_note(api, session, cellar):
    url = open_one(api, cellar["ridge"], cellar["ridge_fridge"])
    rate = text(api.get(url, headers=PHONE))
    assert "1 left in SubZero, rack 3." in rate
    assert rate.count('name="rating"') == 11  # ten half stars and "clear"
    resp = api.put(url, data={"rating": "3.5", "notes": " Brambly. "}, headers=HTMX)
    assert resp.status_code == 204
    session.expire_all()
    tasting = session.scalars(select(TastingEvent)).one()
    assert (tasting.rating, tasting.notes) == (3.5, "Brambly.")
    assert "Saved, 3.5 stars." in text(api.get("/", headers=PHONE))
    # Coming back to it shows what was saved.
    assert 'value="3.5" checked' in text(api.get(url, headers=PHONE))


@pytest.mark.parametrize("rating", ["7", "0.3", "lots"])
def test_bad_rating(api, session, cellar, rating):
    url = open_one(api, cellar["ridge"], cellar["ridge_fridge"])
    resp = api.put(url, data={"rating": rating}, headers=HTMX)
    assert resp.status_code == 400
    assert resp.headers["HX-Retarget"] == "#flash"
    session.expire_all()
    assert session.scalars(select(TastingEvent)).one().rating is None


def test_several_places_asks_which_bottle(api, session, cellar):
    wine = text(api.get(f"/opened/{cellar['ridge']}", headers=PHONE))
    assert f'href="/opened/{cellar["ridge"]}?which=1">Opened one' in wine
    which = text(api.get(f"/opened/{cellar['ridge']}?which=1", headers=PHONE))
    assert "Which bottle did you open?" in which
    assert "Basement" in which and "Rack A1" in which and "4 left" in which
    open_one(api, cellar["ridge"], cellar["ridge_basement"])
    assert lot_qty(session, cellar["ridge_basement"]) == 3
    assert lot_qty(session, cellar["ridge_fridge"]) == 2


def test_which_with_one_place_is_just_the_wine(api, cellar):
    body = text(api.get(f"/opened/{cellar['vajra']}?which=1", headers=PHONE))
    assert "Which bottle" not in body


def test_none_left(api, cellar):
    body = text(api.get(f"/opened/{cellar['muga']}", headers=PHONE))
    assert "No bottles left." in body and ">Opened one<" not in body


def test_undo(api, session, cellar):
    url = open_one(api, cellar["ridge"], cellar["ridge_fridge"])
    resp = api.delete(url, headers=HTMX)
    assert resp.status_code == 204
    assert resp.headers["HX-Redirect"] == f"/opened/{cellar['ridge']}"
    assert session.scalars(select(TastingEvent)).all() == []
    assert lot_qty(session, cellar["ridge_fridge"]) == 2
    assert "Undone. The bottle is back in SubZero, rack 3." in text(
        api.get(f"/opened/{cellar['ridge']}", headers=PHONE)
    )


def test_last_bottle_twice(api, session, cellar):
    open_one(api, cellar["vajra"], cellar["vajra_lot"])
    resp = api.post(f"/opened/{cellar['vajra']}/lots/{cellar['vajra_lot']}", headers=HTMX)
    assert resp.status_code == 409


def test_last_tasted_on_the_wine(api, session, cellar):
    session.add(
        TastingEvent(wine_id=cellar["ridge"], date=date(YEAR - 1, 5, 2), rating=4, notes="Big.")
    )
    session.commit()
    body = text(api.get(f"/opened/{cellar['ridge']}", headers=PHONE))
    assert "Last tasted" in body and "★★★★" in body and "Big." in body
    assert f'href="/wines/{cellar["ridge"]}">All details' in body
