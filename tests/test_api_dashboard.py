from datetime import date, timedelta

import pytest

from wine.models import BottleLot, StorageUnit, TastingEvent, Wine

DASH = "/api/v1/dashboard"
Y = date.today().year


@pytest.fixture
def cellar(session):
    fridge, rack, empty = (
        StorageUnit(name="SubZero"),
        StorageUnit(name="Rack"),
        StorageUnit(name="Garage"),
    )
    session.add_all([fridge, rack, empty])
    montrose = Wine(
        country="France", producer="Montrose", wine_type="red", vintage=2010, drink_to_year=Y + 20
    )
    jamet = Wine(country="France", producer="Jamet", wine_type="red", vintage=2015, drink_to_year=Y)
    krug = Wine(country="France", producer="Krug", wine_type="sparkling")
    chablis = Wine(
        country="France", producer="Dauvissat", wine_type="white", vintage=2012, drink_to_year=Y - 1
    )
    gone = Wine(country="France", producer="Finished", wine_type="white", drink_to_year=Y - 3)
    session.add_all([montrose, jamet, krug, chablis, gone])
    session.flush()
    session.add_all(
        [
            BottleLot(wine=montrose, quantity=6, purchase_price_cents=15_000, storage_unit=fridge),
            BottleLot(wine=montrose, quantity=2, purchase_price_cents=None, storage_unit=rack),
            BottleLot(wine=jamet, quantity=3, purchase_price_cents=9_000, storage_unit=rack),
            BottleLot(wine=krug, quantity=1, purchase_price_cents=25_000, storage_unit=None),
            BottleLot(wine=chablis, quantity=2, purchase_price_cents=8_000, storage_unit=fridge),
            BottleLot(wine=gone, quantity=0, purchase_price_cents=5_000, storage_unit=fridge),
        ]
    )
    session.flush()
    session.add_all(
        [
            TastingEvent(wine=jamet, date=date.today() - timedelta(days=10), rating=4),
            TastingEvent(wine=krug, date=date.today(), rating=5),
            TastingEvent(wine=montrose, date=date.today() - timedelta(days=3)),
        ]
    )
    session.commit()
    return {"fridge": fridge.id, "rack": rack.id, "empty": empty.id}


def test_totals(api, cellar):
    d = api.get(DASH).get_json()
    assert d["totals"] == {
        "bottles": 6 + 2 + 3 + 1 + 2,
        "value_cents": 6 * 15_000 + 3 * 9_000 + 1 * 25_000 + 2 * 8_000,
        "unpriced_bottles": 2,
        "wines_in_stock": 4,
        "inbox_bottles": 0,
        "not_found_bottles": 0,
    }


def test_by_type_in_fixed_order(api, cellar):
    assert api.get(DASH).get_json()["by_type"] == [
        {"wine_type": "red", "bottles": 11, "wines": 2},
        {"wine_type": "white", "bottles": 2, "wines": 1},  # finished white not counted
        {"wine_type": "sparkling", "bottles": 1, "wines": 1},
    ]


def test_by_storage_unit_includes_empty_and_unassigned(api, cellar):
    rows = api.get(DASH).get_json()["by_storage_unit"]
    assert rows == [
        {"storage_unit": {"id": cellar["empty"], "name": "Garage"}, "bottles": 0, "lots": 0},
        {"storage_unit": {"id": cellar["rack"], "name": "Rack"}, "bottles": 5, "lots": 2},
        {"storage_unit": {"id": cellar["fridge"], "name": "SubZero"}, "bottles": 8, "lots": 2},
        {"storage_unit": None, "bottles": 1, "lots": 1},
    ]


def test_drink_window_alerts_only_in_stock(api, cellar):
    d = api.get(DASH).get_json()
    assert [i["producer"] for i in d["drink_soon"]["items"]] == ["Jamet"]
    assert d["drink_soon"]["total"] == 1
    assert [i["producer"] for i in d["past_window"]["items"]] == ["Dauvissat"]  # not "Finished"
    assert d["past_window"]["items"][0]["bottles_on_hand"] == 2


def test_alerts_capped_at_ten_with_total(api, session, cellar):
    for i in range(12):
        w = Wine(
            country="France", producer=f"Soon {i:02d}", wine_type="red", drink_to_year=Y + (i % 2)
        )
        session.add(w)
        session.flush()
        session.add(BottleLot(wine=w, quantity=1))
    session.commit()
    alert = api.get(DASH).get_json()["drink_soon"]
    assert alert["total"] == 13
    assert len(alert["items"]) == 10
    closing = [i["drink_to_year"] for i in alert["items"]]
    assert closing == sorted(closing)  # soonest-closing first


def test_recent_tastings_newest_first(api, cellar):
    recent = api.get(DASH).get_json()["recent_tastings"]
    assert [(t["wine"]["producer"], t["rating"]) for t in recent] == [
        ("Krug", 5.0),
        ("Montrose", None),
        ("Jamet", 4.0),
    ]


def test_recent_tastings_put_undated_last(api, session, cellar):
    session.add(
        TastingEvent(wine_id=session.query(Wine).filter_by(producer="Krug").one().id, date=None)
    )
    session.commit()
    recent = api.get(DASH).get_json()["recent_tastings"]
    assert [(t["wine"]["producer"], t["date"]) for t in recent][-1] == ("Krug", None)
    assert all(t["date"] is not None for t in recent[:-1])


def test_recent_lots_newest_first_and_capped(api, session, cellar):
    w = Wine(country="France", producer="Bulk", wine_type="red")
    session.add(w)
    session.flush()
    for _ in range(12):
        session.add(BottleLot(wine=w, quantity=1))
    session.commit()
    recent = api.get(DASH).get_json()["recent_lots"]
    assert len(recent) == 10
    ids = [lot["id"] for lot in recent]
    assert ids == sorted(ids, reverse=True)
    assert recent[0]["wine"] == {"id": w.id, "producer": "Bulk", "wine_name": None, "vintage": None}
    assert recent[0]["added_at"].endswith("Z")


def test_empty_cellar(api):
    assert api.get(DASH).get_json() == {
        "totals": {
            "bottles": 0,
            "value_cents": 0,
            "unpriced_bottles": 0,
            "wines_in_stock": 0,
            "inbox_bottles": 0,
            "not_found_bottles": 0,
        },
        "by_type": [],
        "by_storage_unit": [],
        "drink_soon": {"items": [], "total": 0},
        "past_window": {"items": [], "total": 0},
        "recent_lots": [],
        "recent_tastings": [],
    }


def test_dashboard_tracks_api_changes(api, cellar):
    """Totals move as bottles are logged through the API."""
    before = api.get(DASH).get_json()["totals"]["bottles"]
    jamet = next(
        i for i in api.get("/api/v1/wines").get_json()["items"] if i["producer"] == "Jamet"
    )
    api.post(f"/api/v1/wines/{jamet['id']}/tastings", json={})
    after = api.get(DASH).get_json()
    assert after["totals"]["bottles"] == before - 1
    assert after["recent_tastings"][0]["wine"]["producer"] == "Jamet"


def test_requires_login(client, migrated_app):
    assert client.get(DASH).status_code == 401
