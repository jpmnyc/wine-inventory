from datetime import date

import pytest
from sqlalchemy.exc import IntegrityError

from wine.models import (
    BottleLot,
    CountChange,
    CountRack,
    StockCount,
    StorageUnit,
    TastingEvent,
    Wine,
)

XHR = {"X-Requested-With": "XMLHttpRequest"}
COUNTS = "/api/v1/counts"
CURRENT = f"{COUNTS}/current"


@pytest.fixture
def cellar(session):
    fridge, basement = StorageUnit(name="SubZero"), StorageUnit(name="Basement")
    ridge = Wine(
        country="France", producer="Ridge", wine_name="Geyserville", wine_type="red", vintage=2021
    )
    barolo = Wine(
        country="France", producer="Vajra", wine_name="Albe", wine_type="red", vintage=2019
    )
    session.add_all([fridge, basement, ridge, barolo])
    session.flush()
    r1 = BottleLot(
        wine=ridge,
        quantity=3,
        storage_unit=fridge,
        rack_number="3",
        purchase_price_cents=4500,
        purchase_source="K&L",
    )
    r2 = BottleLot(wine=ridge, quantity=2, storage_unit=basement, rack_number="B4")
    b1 = BottleLot(wine=barolo, quantity=1, storage_unit=fridge, rack_number="1")
    session.add_all([r1, r2, b1])
    session.commit()
    return {
        "fridge": fridge.id,
        "basement": basement.id,
        "ridge": ridge.id,
        "barolo": barolo.id,
        "r1": r1.id,
        "r2": r2.id,
        "b1": b1.id,
    }


def start(api):
    resp = api.post(COUNTS, json={})
    assert resp.status_code == 201, resp.get_json()
    return resp.get_json()


def change(api, **body):
    return api.post(f"{CURRENT}/changes", json=body)


def lot_numbers(count):
    return {
        e["lot"]["id"]: (e["recorded_quantity"], e["on_shelf"], e["not_found"])
        for e in count["lots"]
    }


def finish(api):
    """Finish without resolutions: bottles still not found keep being looked for."""
    resp = api.post(f"{CURRENT}/finish", json={})
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()


def lot(api, lot_id):
    return api.get(f"/api/v1/lots/{lot_id}").get_json()


# --- open / cancel ----------------------------------------------------------------------


def test_start_get_and_cancel(api, cellar):
    assert api.get(CURRENT).get_json() == {"count": None}
    count = start(api)
    assert (count["changes"], count["racks"], count["lots"]) == ([], [], [])
    assert count["started_at"].endswith("Z")
    assert api.get(CURRENT).get_json()["count"]["id"] == count["id"]

    assert api.delete(CURRENT, headers=XHR).status_code == 204
    assert api.get(CURRENT).get_json() == {"count": None}


def test_only_one_open_count(api, cellar):
    first = start(api)
    resp = api.post(COUNTS, json={})
    assert resp.status_code == 409
    assert resp.get_json()["error"]["details"] == {"count_id": first["id"]}


def test_one_open_count_enforced_by_the_database(session, cellar):
    session.add(StockCount())
    session.commit()
    session.add(StockCount())
    with pytest.raises(IntegrityError):
        session.commit()


@pytest.mark.parametrize(
    ("method", "url", "body"),
    [
        ("delete", CURRENT, None),
        ("post", f"{CURRENT}/changes", {"kind": "extra", "lot_id": 1}),
        ("put", f"{CURRENT}/racks", {"storage_unit_id": 1, "counted": True}),
        ("post", f"{CURRENT}/finish", {}),
    ],
)
def test_actions_need_an_open_count(api, cellar, method, url, body):
    resp = getattr(api, method)(url, json=body, headers=XHR)
    assert resp.status_code == 409


# --- changes ------------------------------------------------------------------------------


def test_missing_and_extra_tally_per_lot(api, cellar):
    start(api)
    change(api, kind="missing", lot_id=cellar["r1"])
    count = change(api, kind="missing", lot_id=cellar["r1"]).get_json()
    count = change(api, kind="extra", lot_id=cellar["b1"], quantity=2).get_json()
    assert lot_numbers(count) == {cellar["r1"]: (3, 1, 2), cellar["b1"]: (1, 3, 0)}
    c = count["changes"][0]
    assert c["kind"] == "missing" and c["quantity"] == 1
    assert c["lot"]["wine"]["producer"] == "Ridge"
    assert c["lot"]["storage_unit"]["name"] == "SubZero" and c["lot"]["rack_number"] == "3"


def test_cant_mark_more_missing_than_on_the_shelf(api, cellar):
    start(api)
    resp = change(api, kind="missing", lot_id=cellar["b1"], quantity=2)
    assert resp.status_code == 400
    assert "only 1" in resp.get_json()["error"]["details"]["fields"]["quantity"]


def test_place_a_missing_bottle_elsewhere(api, cellar):
    start(api)
    change(api, kind="missing", lot_id=cellar["r1"])
    resp = change(
        api,
        kind="placed",
        lot_id=cellar["r1"],
        storage_unit_id=cellar["basement"],
        rack_number="A1",
    )
    assert resp.status_code == 201, resp.get_json()
    count = resp.get_json()
    assert lot_numbers(count)[cellar["r1"]] == (3, 2, 0)
    placed = count["changes"][-1]
    assert (placed["storage_unit"]["name"], placed["rack_number"]) == ("Basement", "A1")

    resp = change(api, kind="placed", lot_id=cellar["r1"], storage_unit_id=cellar["basement"])
    assert resp.status_code == 400  # nothing left to place
    assert "only 0" in resp.get_json()["error"]["details"]["fields"]["quantity"]


def test_new_bottle_needs_nothing_missing(api, cellar):
    start(api)
    resp = change(
        api,
        kind="placed",
        lot_id=cellar["b1"],
        storage_unit_id=cellar["basement"],
        is_new_bottle=True,
    )
    assert resp.status_code == 201
    assert lot_numbers(resp.get_json())[cellar["b1"]] == (1, 1, 0)


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"kind": "lost", "lot_id": "r1"}, "kind"),
        ({"kind": "missing", "lot_id": 999}, "lot_id"),
        ({"kind": "missing", "lot_id": "r1", "quantity": 0}, "quantity"),
        ({"kind": "missing", "lot_id": "r1", "storage_unit_id": "fridge"}, "storage_unit_id"),
        ({"kind": "extra", "lot_id": "r1", "rack_number": "2"}, "rack_number"),
        ({"kind": "extra", "lot_id": "r1", "is_new_bottle": True}, "is_new_bottle"),
        ({"kind": "placed", "lot_id": "r1", "is_new_bottle": True}, "storage_unit_id"),
        ({"kind": "placed", "lot_id": "r1", "storage_unit_id": 999}, "storage_unit_id"),
    ],
)
def test_change_validation(api, cellar, body, field):
    start(api)
    body = {k: cellar.get(v, v) if isinstance(v, str) else v for k, v in body.items()}
    resp = change(api, **body)
    assert resp.status_code == 400, resp.get_json()
    assert field in resp.get_json()["error"]["details"]["fields"]


def test_undo_a_change(api, cellar):
    start(api)
    count = change(api, kind="missing", lot_id=cellar["r1"]).get_json()
    resp = api.delete(f"{CURRENT}/changes/{count['changes'][0]['id']}", headers=XHR)
    assert resp.status_code == 200
    assert resp.get_json()["changes"] == []
    assert api.delete(f"{CURRENT}/changes/999", headers=XHR).status_code == 404


def test_undo_refused_when_later_changes_depend_on_it(api, cellar):
    start(api)
    missing = change(api, kind="missing", lot_id=cellar["r1"]).get_json()["changes"][0]["id"]
    change(api, kind="placed", lot_id=cellar["r1"], storage_unit_id=cellar["basement"])
    assert api.delete(f"{CURRENT}/changes/{missing}", headers=XHR).status_code == 409

    extra = change(api, kind="extra", lot_id=cellar["b1"]).get_json()["changes"][-1]["id"]
    change(api, kind="missing", lot_id=cellar["b1"], quantity=2)
    assert api.delete(f"{CURRENT}/changes/{extra}", headers=XHR).status_code == 409


# --- racks -------------------------------------------------------------------------------


def test_tick_and_untick_racks(api, cellar):
    start(api)
    put = lambda **b: api.put(f"{CURRENT}/racks", json=b)  # noqa: E731
    put(storage_unit_id=cellar["fridge"], rack_number="3", counted=True)
    put(storage_unit_id=cellar["fridge"], rack_number=" 3 ", counted=True)  # same rack, no dup
    count = put(storage_unit_id=cellar["fridge"], rack_number=None, counted=True).get_json()
    assert count["racks"] == [
        {"storage_unit_id": cellar["fridge"], "rack_number": "3"},
        {"storage_unit_id": cellar["fridge"], "rack_number": None},
    ]
    count = put(storage_unit_id=cellar["fridge"], rack_number="3", counted=False).get_json()
    assert count["racks"] == [{"storage_unit_id": cellar["fridge"], "rack_number": None}]
    assert put(storage_unit_id=999, counted=True).status_code == 400


# --- finish --------------------------------------------------------------------------------


def resolve(api, lot_id, resolution):
    resp = api.post(
        f"{CURRENT}/finish", json={"resolutions": [{"lot_id": lot_id, "resolution": resolution}]}
    )
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()


def test_finish_keep_looking(api, cellar):
    start(api)
    change(api, kind="missing", lot_id=cellar["r1"], quantity=2)
    change(api, kind="extra", lot_id=cellar["b1"])
    done = finish(api)  # nothing said: keep looking
    assert (done["bottles_not_found"], done["bottles_drunk"], done["bottles_gone"]) == (2, 0, 0)
    r1 = lot(api, cellar["r1"])
    assert (r1["quantity"], r1["unaccounted_qty"]) == (1, 2)
    assert r1["unaccounted_since"] == date.today().isoformat()
    assert lot(api, cellar["b1"])["quantity"] == 2

    assert api.get(CURRENT).get_json() == {"count": None}
    assert api.get("/api/v1/dashboard").get_json()["totals"]["not_found_bottles"] == 2
    assert api.get(f"/api/v1/wines/{cellar['ridge']}").get_json()["bottles_not_found"] == 2
    items = api.get("/api/v1/wines").get_json()["items"]
    assert {i["producer"]: i["bottles_not_found"] for i in items} == {"Ridge": 2, "Vajra": 0}
    start(api)  # a new count can begin


def test_finish_drunk_logs_undated_tastings_without_taking_bottles_again(api, session, cellar):
    start(api)
    change(api, kind="missing", lot_id=cellar["r1"], quantity=2)
    assert resolve(api, cellar["r1"], "drunk")["bottles_drunk"] == 2
    r1 = lot(api, cellar["r1"])
    assert (r1["quantity"], r1["unaccounted_qty"]) == (1, 0)
    tastings = api.get(f"/api/v1/wines/{cellar['ridge']}").get_json()["tastings"]
    assert [(t["date"], t["bottle_lot_id"], t["rating"]) for t in tastings] == [
        (None, cellar["r1"], None)
    ] * 2


def test_finish_gone(api, cellar):
    start(api)
    change(api, kind="missing", lot_id=cellar["b1"])
    assert resolve(api, cellar["b1"], "gone")["bottles_gone"] == 1
    b1 = lot(api, cellar["b1"])
    assert (b1["quantity"], b1["unaccounted_qty"]) == (0, 0)
    assert api.get(f"/api/v1/wines/{cellar['barolo']}").get_json()["tastings"] == []


def test_placed_bottle_splits_into_a_new_lot_with_purchase_info(api, cellar):
    start(api)
    change(api, kind="missing", lot_id=cellar["r1"])
    change(
        api, kind="placed", lot_id=cellar["r1"], storage_unit_id=cellar["fridge"], rack_number="5"
    )
    finish(api)
    lots = api.get(f"/api/v1/wines/{cellar['ridge']}").get_json()["lots"]
    by_place = {(x["storage_unit"]["name"], x["rack_number"]): x for x in lots}
    assert by_place[("SubZero", "3")]["quantity"] == 2
    new = by_place[("SubZero", "5")]
    assert (new["quantity"], new["purchase_price_cents"], new["purchase_source"]) == (
        1,
        4500,
        "K&L",
    )
    assert new["unaccounted_qty"] == 0 and by_place[("SubZero", "3")]["unaccounted_qty"] == 0


def test_placed_bottle_joins_the_wines_lot_already_there(api, cellar):
    start(api)
    change(api, kind="missing", lot_id=cellar["r1"])
    change(
        api,
        kind="placed",
        lot_id=cellar["r1"],
        storage_unit_id=cellar["basement"],
        rack_number="B4",
    )
    finish(api)
    assert (lot(api, cellar["r1"])["quantity"], lot(api, cellar["r2"])["quantity"]) == (2, 3)
    assert len(api.get(f"/api/v1/wines/{cellar['ridge']}").get_json()["lots"]) == 2


def test_new_bottle_starts_a_lot_without_purchase_info(api, cellar):
    start(api)
    change(
        api,
        kind="placed",
        lot_id=cellar["r1"],
        storage_unit_id=cellar["basement"],
        rack_number="C1",
        is_new_bottle=True,
    )
    finish(api)
    lots = api.get(f"/api/v1/wines/{cellar['ridge']}").get_json()["lots"]
    new = next(x for x in lots if x["rack_number"] == "C1")
    assert (new["quantity"], new["purchase_price_cents"], new["purchase_source"]) == (1, None, None)
    assert lot(api, cellar["r1"])["quantity"] == 3  # untouched


def test_bottle_missing_since_an_earlier_count_found_in_the_next(api, session, cellar):
    start(api)
    change(api, kind="missing", lot_id=cellar["r1"])
    finish(api)
    session.execute(
        BottleLot.__table__.update()
        .where(BottleLot.id == cellar["r1"])
        .values(unaccounted_since=date(2026, 10, 2))
    )
    session.commit()

    count = start(api)
    assert lot_numbers(count) == {cellar["r1"]: (2, 2, 1)}  # listed before any change
    change(
        api,
        kind="placed",
        lot_id=cellar["r1"],
        storage_unit_id=cellar["basement"],
        rack_number="B4",
    )
    finish(api)
    assert lot(api, cellar["r1"])["unaccounted_qty"] == 0
    assert lot(api, cellar["r2"])["quantity"] == 3


def test_earlier_not_found_keeps_its_date_and_can_be_resolved_later(api, session, cellar):
    start(api)
    change(api, kind="missing", lot_id=cellar["r1"])
    finish(api)
    session.execute(
        BottleLot.__table__.update()
        .where(BottleLot.id == cellar["r1"])
        .values(unaccounted_since=date(2026, 10, 2))
    )
    session.commit()

    start(api)
    change(api, kind="missing", lot_id=cellar["r1"])
    finish(api)
    r1 = lot(api, cellar["r1"])
    assert (r1["unaccounted_qty"], r1["unaccounted_since"]) == (2, "2026-10-02")

    start(api)
    assert resolve(api, cellar["r1"], "drunk")["bottles_drunk"] == 2
    assert lot(api, cellar["r1"])["unaccounted_qty"] == 0


def test_tasting_logged_mid_count_still_adds_up(api, cellar):
    start(api)
    change(api, kind="missing", lot_id=cellar["r1"])
    tasted = api.post(
        f"/api/v1/wines/{cellar['ridge']}/tastings", json={"bottle_lot_id": cellar["r1"]}
    )
    assert tasted.status_code == 201  # quantity 3 → 2 meanwhile
    finish(api)
    r1 = lot(api, cellar["r1"])
    assert (r1["quantity"], r1["unaccounted_qty"]) == (1, 1)


def test_bottle_marked_missing_then_logged_as_opened_isnt_taken_twice(api, cellar):
    start(api)
    change(api, kind="missing", lot_id=cellar["b1"])  # the only bottle
    api.post(f"/api/v1/wines/{cellar['barolo']}/tastings", json={"bottle_lot_id": cellar["b1"]})
    done = finish(api)
    b1 = lot(api, cellar["b1"])
    assert (b1["quantity"], b1["unaccounted_qty"], done["bottles_not_found"]) == (0, 0, 0)


@pytest.mark.parametrize(
    ("resolutions", "field"),
    [
        ([{"lot_id": "b1", "resolution": "keep"}], "resolutions.b1"),  # nothing to resolve
        ([{"lot_id": "r1", "resolution": "lost"}], "resolutions.0.resolution"),
        (
            [{"lot_id": "r1", "resolution": "keep"}, {"lot_id": "r1", "resolution": "gone"}],
            "resolutions",
        ),
    ],
)
def test_finish_validation_changes_nothing(api, cellar, resolutions, field):
    start(api)
    change(api, kind="missing", lot_id=cellar["r1"])
    body = [{**r, "lot_id": cellar[r["lot_id"]]} for r in resolutions]
    resp = api.post(f"{CURRENT}/finish", json={"resolutions": body})
    assert resp.status_code == 400
    field = field.replace("b1", str(cellar["b1"]))
    assert field in resp.get_json()["error"]["details"]["fields"]
    assert api.get(CURRENT).get_json()["count"] is not None
    assert lot(api, cellar["r1"])["quantity"] == 3


# --- things in use by an open count ----------------------------------------------------------


def test_lot_and_unit_used_by_open_count_cant_be_deleted(api, session, cellar):
    garage = StorageUnit(name="Garage")
    session.add(garage)
    spare = BottleLot(wine_id=cellar["barolo"], quantity=1)
    session.add(spare)
    session.commit()
    start(api)
    change(api, kind="extra", lot_id=spare.id)
    change(api, kind="placed", lot_id=cellar["b1"], storage_unit_id=garage.id, is_new_bottle=True)
    assert api.delete(f"/api/v1/lots/{spare.id}", headers=XHR).status_code == 409
    assert api.delete(f"/api/v1/storage-units/{garage.id}", headers=XHR).status_code == 409

    api.delete(CURRENT, headers=XHR)  # cancelling frees both
    assert api.delete(f"/api/v1/lots/{spare.id}", headers=XHR).status_code == 204
    assert api.delete(f"/api/v1/storage-units/{garage.id}", headers=XHR).status_code == 204


def test_cancel_discards_changes_and_touches_no_lots(api, session, cellar):
    start(api)
    change(api, kind="missing", lot_id=cellar["r1"], quantity=3)
    api.put(f"{CURRENT}/racks", json={"storage_unit_id": cellar["fridge"], "counted": True})
    api.delete(CURRENT, headers=XHR)
    assert lot(api, cellar["r1"])["quantity"] == 3
    assert session.query(TastingEvent).count() == 0
    assert session.query(CountChange).count() == session.query(CountRack).count() == 0
