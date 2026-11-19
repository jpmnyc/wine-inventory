"""Locations and the stock count (task 10.6), driven from the page as a browser would."""

import html
import re

import pytest
from sqlalchemy import select

from wine.models import BottleLot, Capture, CountChange, StockCount, StorageUnit, TastingEvent, Wine
from wine.services.locations import rack_sort_key

HTMX = {"HX-Request": "true", "X-Requested-With": "XMLHttpRequest"}


def text(resp):
    return re.sub(r"\s+", " ", html.unescape(resp.get_data(as_text=True)))


@pytest.fixture
def cellar(session):
    """SubZero: Ridge on racks 2 and 10, Montrose on no rack. Basement: more Ridge."""
    fridge = StorageUnit(name="SubZero")
    basement = StorageUnit(name="Basement")
    ridge = Wine(
        producer="Ridge", wine_name="Geyserville", wine_type="red", vintage=2021, country="USA"
    )
    montrose = Wine(producer="Château Montrose", wine_type="red", vintage=2010, country="France")
    yquem = Wine(producer="Yquem", wine_type="dessert", vintage=2009, country="France")
    session.add_all([fridge, basement, ridge, montrose, yquem])
    session.flush()
    lots = {
        "ridge10": BottleLot(wine=ridge, quantity=3, storage_unit=fridge, rack_number="10"),
        "ridge2": BottleLot(wine=ridge, quantity=1, storage_unit=fridge, rack_number="2"),
        "montrose": BottleLot(wine=montrose, quantity=2, storage_unit=fridge, rack_number=None),
        "ridge_a1": BottleLot(wine=ridge, quantity=2, storage_unit=basement, rack_number="A1"),
        "yquem": BottleLot(wine=yquem, quantity=1, storage_unit=basement, rack_number="B1"),
    }
    session.add_all(lots.values())
    session.commit()
    ids = {k: v.id for k, v in lots.items()}
    ids |= {"fridge": fridge.id, "basement": basement.id}
    ids |= {"wine_ridge": ridge.id, "wine_yquem": yquem.id}
    return ids


def page(client, unit):
    resp = client.get(f"/locations?unit={unit}")
    assert resp.status_code == 200
    return text(resp)


def step(client, unit, lot, direction):
    resp = client.post(
        f"/locations/lots/{lot}/step", data={"unit": unit, "direction": direction}, headers=HTMX
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return text(resp)


def found(client, unit, rack, **which):
    data = {"unit": unit, "rack": rack, **which}
    resp = client.post("/locations/found", data=data, headers=HTMX)
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return text(resp)


def qty(session, lot_id):
    session.expire_all()
    lot = session.get(BottleLot, lot_id)
    return lot.quantity, lot.unaccounted_qty


def changes(session):
    session.expire_all()
    return [(c.kind, c.lot_id, c.quantity) for c in session.scalars(select(CountChange))]


def not_found_panel(body):
    return body.split('aria-label="Not found yet"')[1]


# --- the page --------------------------------------------------------------------------------


def test_no_units_yet(api):
    body = page(api, "")
    assert "No storage units yet." in body


def test_unit_rack_by_rack(api, cellar):
    body = page(api, cellar["fridge"])
    # Racks in natural order, unracked last; each lot with its count.
    assert body.index("Rack 2") < body.index("Rack 10") < body.index("No rack set")
    assert "Château Montrose" in body and "Yquem" not in body.split("Not found yet")[0]
    assert 'SubZero</strong> <span class="muted small">6 bottles' in body
    assert 'Basement</strong> <span class="muted small">3 bottles' in body
    assert "0 of 3 racks counted in SubZero" in body
    assert "Count in progress" not in body  # nothing changed, so no count yet
    assert api.get("/locations").status_code == 200  # defaults to the first unit


def test_rack_sort_key():
    racks = ["10", None, "2", "A10", "A2", "b1"]
    assert sorted(racks, key=rack_sort_key) == ["2", "10", "A2", "A10", "b1", None]


def test_inbox_bottles_for_the_unit_are_listed(api, session, cellar):
    session.add(
        Capture(producer="Pépière", quantity=2, storage_unit_id=cellar["fridge"], rack_number="4")
    )
    session.commit()
    body = page(api, cellar["fridge"])
    assert "Inbox, not processed yet" in body
    capture_id = session.scalar(select(Capture.id))
    assert f'href="/inbox/{capture_id}">Process' in body
    assert "+2 in Inbox" in body


def test_bottles_without_a_location_are_mentioned(api, session, cellar):
    session.add(BottleLot(wine_id=cellar["wine_ridge"], quantity=4))
    session.commit()
    assert "4 bottles have no location set" in page(api, cellar["fridge"])


# --- − and + ---------------------------------------------------------------------------------


def test_minus_starts_a_count_and_moves_one_to_not_found(api, session, cellar):
    body = step(api, cellar["fridge"], cellar["ridge10"], -1)
    assert session.scalar(select(StockCount.id)) is not None
    assert changes(session) == [("missing", cellar["ridge10"], 1)]
    assert "1 not here" in body and "Count in progress" in body
    assert "From SubZero · rack 10" in not_found_panel(body)
    assert qty(session, cellar["ridge10"]) == (3, 0)  # nothing applied until Finish


def test_plus_brings_a_missing_one_back_then_counts_extra(api, session, cellar):
    unit, lot = cellar["fridge"], cellar["ridge2"]
    step(api, unit, lot, -1)
    step(api, unit, lot, 1)  # turned up after all
    assert changes(session) == []
    body = step(api, unit, lot, 1)
    assert changes(session) == [("extra", lot, 1)]
    assert "1 more than recorded" in body
    step(api, unit, lot, -1)  # takes the extra back first
    assert changes(session) == []


def test_minus_stops_at_an_empty_shelf(api, cellar):
    unit, lot = cellar["fridge"], cellar["ridge2"]
    body = step(api, unit, lot, -1)
    # The row stays (it changed), at 0, with − disabled.
    assert re.search(r'title="Not here"[^>]*disabled>−', body)
    resp = api.post(
        f"/locations/lots/{lot}/step", data={"unit": unit, "direction": -1}, headers=HTMX
    )
    assert resp.status_code == 409
    assert "no bottles of this lot left" in resp.get_data(as_text=True)


def test_bad_direction(api, cellar):
    resp = api.post(f"/locations/lots/{cellar['ridge2']}/step", data={"direction": 3}, headers=HTMX)
    assert resp.status_code == 400


# --- Found one here ----------------------------------------------------------------------------


def test_found_one_here_from_not_found(api, session, cellar):
    unit = cellar["fridge"]
    step(api, unit, cellar["ridge10"], -1)
    picker = text(api.get(f"/locations/found?unit={unit}&rack=2", headers=HTMX))
    assert "Put a bottle on rack 2" in picker and "1 not found" in picker
    body = found(api, unit, "2", lot_id=cellar["ridge10"])
    assert changes(session) == [("missing", cellar["ridge10"], 1), ("placed", cellar["ridge10"], 1)]
    assert "Found here" in body and "was SubZero · 10" in body
    assert "Empty." in not_found_panel(body)


def test_found_back_on_its_own_rack_undoes_the_missing(api, session, cellar):
    unit = cellar["fridge"]
    step(api, unit, cellar["montrose"], -1)
    found(api, unit, "", lot_id=cellar["montrose"])  # the no-rack shelf it came from
    assert changes(session) == []


def test_found_one_here_from_a_cellar_search_moves_it(api, session, cellar):
    unit, rack = cellar["fridge"], "2"
    results = text(
        api.get(f"/locations/found/search?unit={unit}&rack={rack}&q=geyserville", headers=HTMX)
    )
    assert "move from" in results  # a Ridge lot elsewhere still has bottles
    found(api, unit, rack, wine_id=cellar["wine_ridge"])
    kinds = changes(session)
    assert [k for k, *_ in kinds] == ["missing", "placed"]
    assert kinds[0][1] == kinds[1][1] != cellar["ridge2"]  # from another lot, not this rack's


def test_found_one_here_with_none_on_the_shelf_is_an_extra_bottle(api, session, cellar):
    unit = cellar["fridge"]
    step(api, cellar["basement"], cellar["yquem"], -1)
    results = text(api.get(f"/locations/found/search?unit={unit}&rack=2&q=yquem", headers=HTMX))
    assert "extra bottle" in results
    body = found(api, unit, "2", wine_id=cellar["wine_yquem"])
    placed = session.scalars(select(CountChange).where(CountChange.kind == "placed")).one()
    assert placed.is_new_bottle
    assert "Extra bottle" in body
    assert "Yquem" in not_found_panel(body)  # its own bottle is still missing


def test_search_for_nothing_and_no_match(api, cellar):
    unit = cellar["fridge"]
    assert text(api.get(f"/locations/found/search?unit={unit}&q=", headers=HTMX)).strip() == ""
    none = text(api.get(f"/locations/found/search?unit={unit}&q=zzz", headers=HTMX))
    assert "Not in the cellar" in none


def test_new_wine_goes_to_the_inbox_on_this_rack(api, session, cellar):
    unit = cellar["fridge"]
    resp = api.post(
        "/locations/found/new",
        data={"unit": unit, "rack": "2", "producer": "Pépière", "vintage": "2020", "quantity": "2"},
        headers=HTMX,
    )
    assert resp.status_code == 200
    body = text(resp)
    capture = session.scalars(select(Capture)).one()
    assert (capture.producer, capture.vintage, capture.quantity) == ("Pépière", 2020, 2)
    assert (capture.storage_unit_id, capture.rack_number) == (unit, "2")
    assert capture.note == "Found during a stock count"
    assert 'id="flash" aria-live="polite" hx-swap-oob="true"' in body
    assert "2 bottles of Pépière added to the Inbox" in body
    assert "Inbox, not processed yet" in body


def test_new_wine_needs_a_producer(api, session, cellar):
    resp = api.post(
        "/locations/found/new",
        data={"unit": cellar["fridge"], "rack": "2", "vintage": "20x"},
        headers=HTMX,
    )
    assert resp.status_code == 400
    assert "Enter the producer." in resp.get_data(as_text=True)
    assert session.scalar(select(Capture.id)) is None


def test_undo_a_placed_bottle(api, session, cellar):
    unit = cellar["fridge"]
    step(api, unit, cellar["ridge10"], -1)
    found(api, unit, "2", lot_id=cellar["ridge10"])
    placed = session.scalars(select(CountChange).where(CountChange.kind == "placed")).one()
    resp = api.delete(f"/locations/changes/{placed.id}", data={"unit": unit}, headers=HTMX)
    assert resp.status_code == 200
    assert changes(session) == [("missing", cellar["ridge10"], 1)]  # back in Not found yet


# --- Counted ------------------------------------------------------------------------------------


def test_tick_racks_counted(api, cellar):
    unit = cellar["fridge"]
    resp = api.put(
        "/locations/racks", data={"unit": unit, "rack": "2", "counted": "1"}, headers=HTMX
    )
    body = text(resp)
    assert "1 of 3 racks counted in SubZero" in body and "width: 33%" in body
    body = text(api.put("/locations/racks", data={"unit": unit, "rack": ""}, headers=HTMX))
    assert "1 of 3 racks counted" in body  # unticking one that wasn't ticked
    body = text(
        api.put("/locations/racks", data={"unit": unit, "rack": "", "counted": "1"}, headers=HTMX)
    )
    assert "2 of 3 racks counted" in body
    body = text(api.put("/locations/racks", data={"unit": unit, "rack": "2"}, headers=HTMX))
    assert "1 of 3 racks counted" in body


# --- finish and cancel -------------------------------------------------------------------------


def test_finish_with_resolutions(api, session, cellar):
    unit = cellar["fridge"]
    step(api, unit, cellar["ridge10"], -1)  # gone
    step(api, unit, cellar["montrose"], -1)  # drunk
    step(api, cellar["basement"], cellar["yquem"], -1)  # keep looking
    step(api, unit, cellar["ridge2"], 1)  # one extra

    finish = text(api.get(f"/locations/finish?unit={unit}"))
    assert "1 more than recorded" in finish
    for key in ("ridge10", "montrose", "yquem"):
        assert f'name="resolution-{cellar[key]}" value="keep" checked' in finish

    resp = api.post(
        "/locations/finish",
        data={
            "unit": unit,
            f"resolution-{cellar['ridge10']}": "gone",
            f"resolution-{cellar['montrose']}": "drunk",
            f"resolution-{cellar['yquem']}": "keep",
        },
        headers=HTMX,
    )
    assert resp.status_code == 204
    assert resp.headers["HX-Redirect"] == f"/locations?unit={unit}"
    assert qty(session, cellar["ridge10"]) == (2, 0)
    assert qty(session, cellar["montrose"]) == (1, 0)
    assert qty(session, cellar["yquem"]) == (0, 1)
    assert qty(session, cellar["ridge2"]) == (2, 0)
    assert len(session.scalars(select(TastingEvent)).all()) == 1
    assert session.scalar(select(StockCount.is_open)) is None

    body = page(api, unit)
    assert "Count finished. 1 logged as drunk. 1 removed. 1 still not found." in body
    assert "Count in progress" not in body
    assert "Yquem" in not_found_panel(body)


def test_finish_page_without_a_count_goes_back(api, cellar):
    resp = api.get("/locations/finish")
    assert resp.status_code == 303 and resp.headers["Location"] == "/locations"


def test_cancel_count_changes_nothing(api, session, cellar):
    unit = cellar["fridge"]
    step(api, unit, cellar["ridge10"], -1)
    found(api, unit, "2", lot_id=cellar["ridge10"])
    resp = api.delete("/locations/count", data={"unit": unit}, headers=HTMX)
    assert resp.status_code == 204
    assert session.scalar(select(StockCount.id)) is None
    assert qty(session, cellar["ridge10"]) == (3, 0)
    assert "Count cancelled." in page(api, unit)


# --- done when: started on one device, continued on another, finished -------------------------


def test_count_carries_across_devices(migrated_app, cellar, password):
    phone, laptop = migrated_app.test_client(), migrated_app.test_client()
    for device in (phone, laptop):
        resp = device.post("/api/v1/auth/login", json={"password": password})
        assert resp.status_code == 200

    unit = cellar["fridge"]
    step(phone, unit, cellar["ridge10"], -1)
    phone.put("/locations/racks", data={"unit": unit, "rack": "10", "counted": "1"}, headers=HTMX)

    body = page(laptop, unit)
    assert "Count in progress" in body and "1 not here" in body
    assert "1 of 3 racks counted in SubZero" in body
    found(laptop, unit, "", lot_id=cellar["ridge10"])  # it was on the unracked shelf
    resp = laptop.post("/locations/finish", data={"unit": unit}, headers=HTMX)
    assert resp.status_code == 204

    body = page(phone, unit)
    assert "Count in progress" not in body
    with migrated_app.app_context():
        s = migrated_app.extensions["db_sessionmaker"]()
        racked = s.get(BottleLot, cellar["ridge10"])
        moved = s.scalars(
            select(BottleLot).where(
                BottleLot.wine_id == cellar["wine_ridge"], BottleLot.rack_number.is_(None)
            )
        ).one()
        assert (racked.quantity, racked.unaccounted_qty, moved.quantity) == (2, 0, 1)
        s.close()


def test_plus_takes_one_off_a_change_of_several(api, session, cellar):
    """A change for 2 bottles (made through the API) shrinks one at a time."""
    assert api.post("/api/v1/counts", headers=HTMX).status_code == 201
    resp = api.post(
        "/api/v1/counts/current/changes",
        json={"kind": "missing", "lot_id": cellar["ridge10"], "quantity": 2},
        headers=HTMX,
    )
    assert resp.status_code == 201, resp.get_json()
    step(api, cellar["fridge"], cellar["ridge10"], 1)
    assert changes(session) == [("missing", cellar["ridge10"], 1)]
    step(api, cellar["fridge"], cellar["ridge10"], 1)
    assert changes(session) == []
