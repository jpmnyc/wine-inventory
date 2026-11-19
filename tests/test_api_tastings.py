from datetime import date, timedelta

import pytest
from sqlalchemy import text

from wine.exceptions import ConflictError
from wine.models import BottleLot, TastingEvent, Wine
from wine.services import tastings as svc

XHR = {"X-Requested-With": "XMLHttpRequest"}


@pytest.fixture
def cellar(session):
    a = Wine(
        country="France", producer="Ridge", wine_name="Monte Bello", wine_type="red", vintage=2016
    )
    b = Wine(
        country="France",
        producer="Dauvissat",
        wine_name="Les Clos",
        wine_type="white",
        vintage=2019,
    )
    session.add_all([a, b])
    session.flush()
    lot_a1 = BottleLot(wine=a, quantity=3)
    lot_b1 = BottleLot(wine=b, quantity=2)
    session.add_all([lot_a1, lot_b1])
    session.commit()
    return {"a": a.id, "b": b.id, "lot_a1": lot_a1.id, "lot_b1": lot_b1.id}


def add_lot(session, wine_id, quantity):
    lot = BottleLot(wine_id=wine_id, quantity=quantity)
    session.add(lot)
    session.commit()
    return lot.id


def qty(session, lot_id):
    return session.execute(
        text("SELECT quantity FROM bottle_lots WHERE id = :id"), {"id": lot_id}
    ).scalar_one()


def log(api, wine_id, **body):
    return api.post(f"/api/v1/wines/{wine_id}/tastings", json=body)


# --- consuming a bottle ------------------------------------------------------


def test_log_with_explicit_lot_decrements(api, session, cellar):
    resp = log(api, cellar["a"], bottle_lot_id=cellar["lot_a1"], rating=4.5, notes="Great")
    assert resp.status_code == 201, resp.get_json()
    t = resp.get_json()
    assert t == {
        "id": t["id"],
        "wine_id": cellar["a"],
        "date": date.today().isoformat(),
        "rating": 4.5,
        "notes": "Great",
        "bottle_lot_id": cellar["lot_a1"],
        "photo_url": None,
        "bottle_lot": {"id": cellar["lot_a1"], "quantity": 2},
    }
    assert qty(session, cellar["lot_a1"]) == 2


def test_single_stocked_lot_chosen_automatically(api, session, cellar):
    add_lot(session, cellar["a"], 0)  # an empty lot doesn't count as a choice
    t = log(api, cellar["a"]).get_json()
    assert t["bottle_lot_id"] == cellar["lot_a1"]
    assert qty(session, cellar["lot_a1"]) == 2


def test_several_stocked_lots_require_a_choice(api, session, cellar):
    second = add_lot(session, cellar["a"], 1)
    resp = log(api, cellar["a"])
    assert resp.status_code == 400
    message = resp.get_json()["error"]["details"]["fields"]["bottle_lot_id"]
    assert f"{cellar['lot_a1']}, {second}" in message
    assert qty(session, cellar["lot_a1"]) == 3 and qty(session, second) == 1


def test_no_stock_logs_without_lot(api, session, cellar):
    session.execute(
        text("UPDATE bottle_lots SET quantity = 0 WHERE id = :id"), {"id": cellar["lot_a1"]}
    )
    session.commit()
    t = log(api, cellar["a"]).get_json()
    assert t["bottle_lot_id"] is None and t["bottle_lot"] is None


def test_consume_false_leaves_stock_alone(api, session, cellar):
    t = log(api, cellar["a"], consume=False, notes="At a restaurant").get_json()
    assert t["bottle_lot_id"] is None
    assert qty(session, cellar["lot_a1"]) == 3


def test_consume_false_with_lot_rejected(api, cellar):
    resp = log(api, cellar["a"], consume=False, bottle_lot_id=cellar["lot_a1"])
    assert resp.status_code == 400


def test_empty_lot_conflicts(api, session, cellar):
    empty = add_lot(session, cellar["a"], 0)
    resp = log(api, cellar["a"], bottle_lot_id=empty)
    assert resp.status_code == 409
    assert resp.get_json()["error"]["details"] == {"bottle_lot_id": empty, "quantity": 0}
    assert session.query(TastingEvent).count() == 0


def test_lot_of_another_wine_rejected(api, session, cellar):
    resp = log(api, cellar["a"], bottle_lot_id=cellar["lot_b1"])
    assert resp.status_code == 400
    assert "different wine" in resp.get_json()["error"]["details"]["fields"]["bottle_lot_id"]
    assert qty(session, cellar["lot_b1"]) == 2


def test_unknown_lot_rejected(api, cellar):
    resp = log(api, cellar["a"], bottle_lot_id=999)
    assert resp.status_code == 400


def test_drinking_down_to_zero(api, session, cellar):
    for expected in [2, 1, 0]:
        t = log(api, cellar["a"], bottle_lot_id=cellar["lot_a1"]).get_json()
        assert t["bottle_lot"]["quantity"] == expected
    assert log(api, cellar["a"], bottle_lot_id=cellar["lot_a1"]).status_code == 409
    wine = api.get(f"/api/v1/wines/{cellar['a']}").get_json()
    assert wine["bottles_on_hand"] == 0
    assert len(wine["tastings"]) == 3


# --- atomicity and races -------------------------------------------------------


def test_failure_while_saving_tasting_leaves_quantity_unchanged(
    api, app, session, cellar, monkeypatch
):
    def boom(self):
        raise RuntimeError("simulated failure during flush")

    monkeypatch.setattr(TastingEvent, "validate", boom)
    app.config["PROPAGATE_EXCEPTIONS"] = False
    resp = log(api, cellar["a"], bottle_lot_id=cellar["lot_a1"])
    assert resp.status_code == 500
    assert qty(session, cellar["lot_a1"]) == 3
    assert session.query(TastingEvent).count() == 0


def test_concurrent_last_bottle_only_one_wins(migrated_app, cellar):
    make = migrated_app.extensions["db_sessionmaker"]
    with make() as setup:
        setup.execute(
            text("UPDATE bottle_lots SET quantity = 1 WHERE id = :id"), {"id": cellar["lot_a1"]}
        )
        setup.commit()

    slow = make()
    slow.get(BottleLot, cellar["lot_a1"])  # caches quantity=1, as if it read just before...

    with make() as fast:  # ...another device logged the last bottle first
        svc.log_tasting(fast, cellar["a"], bottle_lot_id=cellar["lot_a1"])

    with pytest.raises(ConflictError):
        svc.log_tasting(slow, cellar["a"], bottle_lot_id=cellar["lot_a1"])
    slow.close()

    with make() as check:
        assert qty(check, cellar["lot_a1"]) == 0
        assert check.query(TastingEvent).count() == 1


# --- validation ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"rating": 4.3}, "rating"),
        ({"rating": 6}, "rating"),
        ({"rating": "4"}, "rating"),
        ({"date": (date.today() + timedelta(days=3)).isoformat()}, "date"),
        ({"date": "yesterday"}, "date"),
        ({"consume": "yes"}, "consume"),
        ({"photo_path": "/x.jpg"}, "photo_path"),
    ],
)
def test_log_validation(api, session, cellar, body, field):
    resp = log(api, cellar["a"], **body)
    assert resp.status_code == 400, resp.get_json()
    assert field in resp.get_json()["error"]["details"]["fields"]
    assert qty(session, cellar["lot_a1"]) == 3  # nothing consumed


def test_omitted_date_is_today_explicit_null_is_unknown(api, session, cellar):
    assert log(api, cellar["a"], consume=False).get_json()["date"] == date.today().isoformat()
    resp = log(api, cellar["a"], bottle_lot_id=cellar["lot_a1"], date=None)
    assert resp.status_code == 201, resp.get_json()
    t = resp.get_json()
    assert t["date"] is None
    assert t["bottle_lot"] == {"id": cellar["lot_a1"], "quantity": 2}
    stored = session.execute(
        text("SELECT date FROM tasting_events WHERE id = :id"), {"id": t["id"]}
    ).scalar_one()
    assert stored is None  # NULL in the DB, not defaulted to today
    assert api.get(f"/api/v1/tastings/{t['id']}").get_json()["date"] is None


def test_undated_tastings_listed_after_dated_in_wine_detail(api, cellar):
    undated = log(api, cellar["a"], consume=False, date=None).get_json()["id"]
    old = log(api, cellar["a"], consume=False, date="2020-05-01").get_json()["id"]
    new = log(api, cellar["a"], consume=False).get_json()["id"]
    tastings = api.get(f"/api/v1/wines/{cellar['a']}").get_json()["tastings"]
    assert [t["id"] for t in tastings] == [new, old, undated]


def test_past_date_and_tomorrow_allowed(api, cellar):
    for d in [date(2020, 12, 31), date.today() + timedelta(days=1)]:
        resp = log(api, cellar["a"], consume=False, date=d.isoformat())
        assert resp.status_code == 201
        assert resp.get_json()["date"] == d.isoformat()


def test_log_for_missing_wine_404(api, cellar):
    assert log(api, 999).status_code == 404


# --- edit / delete -------------------------------------------------------------


def test_patch_rating_notes_date(api, cellar):
    t = log(api, cellar["a"], rating=3).get_json()
    resp = api.patch(
        f"/api/v1/tastings/{t['id']}",
        json={"rating": 3.5, "notes": "Opened up", "date": "2025-01-02"},
    )
    assert resp.status_code == 200
    got = resp.get_json()
    assert (got["rating"], got["notes"], got["date"]) == (3.5, "Opened up", "2025-01-02")
    assert got["bottle_lot_id"] == t["bottle_lot_id"]


def test_patch_date_to_unknown_and_back(api, cellar):
    t = log(api, cellar["a"]).get_json()
    got = api.patch(f"/api/v1/tastings/{t['id']}", json={"date": None}).get_json()
    assert got["date"] is None
    got = api.patch(f"/api/v1/tastings/{t['id']}", json={"date": "2025-01-02"}).get_json()
    assert got["date"] == "2025-01-02"


def test_patch_can_clear_rating_and_notes(api, cellar):
    t = log(api, cellar["a"], rating=3, notes="x").get_json()
    got = api.patch(f"/api/v1/tastings/{t['id']}", json={"rating": None, "notes": None}).get_json()
    assert got["rating"] is None and got["notes"] is None


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"bottle_lot_id": 1}, "bottle_lot_id"),
        ({"wine_id": 2}, "wine_id"),
        ({"rating": 9}, "rating"),
    ],
)
def test_patch_validation(api, cellar, body, field):
    t = log(api, cellar["a"]).get_json()
    resp = api.patch(f"/api/v1/tastings/{t['id']}", json=body)
    assert resp.status_code == 400
    assert field in resp.get_json()["error"]["details"]["fields"]


def test_delete_restores_bottle(api, session, cellar):
    t = log(api, cellar["a"], bottle_lot_id=cellar["lot_a1"]).get_json()
    assert qty(session, cellar["lot_a1"]) == 2
    resp = api.delete(f"/api/v1/tastings/{t['id']}", headers=XHR)
    assert resp.status_code == 200
    assert resp.get_json() == {"bottle_lot": {"id": cellar["lot_a1"], "quantity": 3}}
    assert qty(session, cellar["lot_a1"]) == 3
    assert api.get(f"/api/v1/tastings/{t['id']}").status_code == 404


def test_delete_lotless_tasting(api, session, cellar):
    t = log(api, cellar["a"], consume=False).get_json()
    resp = api.delete(f"/api/v1/tastings/{t['id']}", headers=XHR)
    assert resp.get_json() == {"bottle_lot": None}
    assert qty(session, cellar["lot_a1"]) == 3


def test_lot_deletable_after_its_tastings_are_deleted(api, cellar):
    t = log(api, cellar["a"], bottle_lot_id=cellar["lot_a1"]).get_json()
    assert api.delete(f"/api/v1/lots/{cellar['lot_a1']}", headers=XHR).status_code == 409
    api.delete(f"/api/v1/tastings/{t['id']}", headers=XHR)
    assert api.delete(f"/api/v1/lots/{cellar['lot_a1']}", headers=XHR).status_code == 204


def test_get_tasting(api, cellar):
    t = log(api, cellar["a"]).get_json()
    assert api.get(f"/api/v1/tastings/{t['id']}").get_json() == t


def test_missing_tasting_404(api, cellar):
    assert api.get("/api/v1/tastings/999").status_code == 404
    assert api.patch("/api/v1/tastings/999", json={"rating": 1}).status_code == 404
    assert api.delete("/api/v1/tastings/999", headers=XHR).status_code == 404


def test_requires_login(client, cellar):
    assert client.post(f"/api/v1/wines/{cellar['a']}/tastings", json={}).status_code == 401
