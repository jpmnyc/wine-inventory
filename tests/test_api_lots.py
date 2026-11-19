from datetime import date

import pytest

from wine.models import BottleLot, StorageUnit, TastingEvent, Wine

XHR = {"X-Requested-With": "XMLHttpRequest"}


@pytest.fixture
def setup(session):
    fridge, rack = StorageUnit(name="SubZero"), StorageUnit(name="WineEnthusiastLeft")
    wine = Wine(
        country="France", producer="Ridge", wine_name="Monte Bello", wine_type="red", vintage=2016
    )
    session.add_all([fridge, rack, wine])
    session.commit()
    return {"wine": wine.id, "fridge": fridge.id, "rack": rack.id}


def lots_url(wine_id):
    return f"/api/v1/wines/{wine_id}/lots"


def lot_url(lot_id):
    return f"/api/v1/lots/{lot_id}"


def make_lot(api, setup, **fields):
    body = {"quantity": 6, "storage_unit_id": setup["fridge"], "rack_number": "3", **fields}
    return api.post(lots_url(setup["wine"]), json=body)


def test_create_and_get_lot(api, setup):
    resp = make_lot(
        api,
        setup,
        purchase_date="2024-03-01",
        purchase_price_cents=24_999,
        purchase_source="  K&L   Wines ",
    )
    assert resp.status_code == 201, resp.get_json()
    lot = resp.get_json()
    assert lot == {
        "id": lot["id"],
        "wine_id": setup["wine"],
        "quantity": 6,
        "purchase_date": "2024-03-01",
        "purchase_price_cents": 24_999,
        "purchase_source": "K&L Wines",
        "storage_unit": {"id": setup["fridge"], "name": "SubZero"},
        "rack_number": "3",
        "added_at": lot["added_at"],
        "unaccounted_qty": 0,
        "unaccounted_since": None,
    }
    assert lot["added_at"].endswith("Z")
    assert api.get(lot_url(lot["id"])).get_json() == lot


def test_minimal_lot(api, setup):
    lot = api.post(lots_url(setup["wine"]), json={"quantity": 1}).get_json()
    assert lot["storage_unit"] is None
    assert lot["purchase_price_cents"] is None


def test_lot_appears_in_wine_detail(api, setup):
    make_lot(api, setup, quantity=6)
    make_lot(api, setup, quantity=3, storage_unit_id=setup["rack"])
    wine = api.get(f"/api/v1/wines/{setup['wine']}").get_json()
    assert wine["bottles_on_hand"] == 9
    assert [lot["storage_unit"]["name"] for lot in wine["lots"]] == [
        "SubZero",
        "WineEnthusiastLeft",
    ]


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({}, "quantity"),
        ({"quantity": 0}, "quantity"),
        ({"quantity": -1}, "quantity"),
        ({"quantity": 2.5}, "quantity"),
        ({"quantity": 1, "purchase_price_cents": -1}, "purchase_price_cents"),
        ({"quantity": 1, "purchase_price_cents": 19.99}, "purchase_price_cents"),
        ({"quantity": 1, "purchase_date": "03/01/2024"}, "purchase_date"),
        ({"quantity": 1, "storage_unit_id": 999}, "storage_unit_id"),
        ({"quantity": 1, "rack_number": "x" * 51}, "rack_number"),
        ({"quantity": 1, "wine_id": 2}, "wine_id"),
    ],
)
def test_create_validation(api, setup, body, field):
    resp = api.post(lots_url(setup["wine"]), json=body)
    assert resp.status_code == 400, resp.get_json()
    assert field in resp.get_json()["error"]["details"]["fields"]


def test_create_for_missing_wine_404(api, setup):
    resp = api.post(lots_url(999), json={"quantity": 1})
    assert resp.status_code == 404
    assert resp.get_json()["error"]["details"] == {"kind": "wine", "id": 999}


def test_move_lot_between_storage_units(api, setup):
    lot = make_lot(api, setup).get_json()
    resp = api.patch(
        lot_url(lot["id"]), json={"storage_unit_id": setup["rack"], "rack_number": "B2"}
    )
    assert resp.status_code == 200
    moved = resp.get_json()
    assert moved["storage_unit"] == {"id": setup["rack"], "name": "WineEnthusiastLeft"}
    assert moved["rack_number"] == "B2"
    assert moved["quantity"] == 6  # untouched

    counts = {
        u["name"]: (u["lot_count"], u["bottle_count"])
        for u in api.get("/api/v1/storage-units").get_json()["items"]
    }
    assert counts == {"SubZero": (0, 0), "WineEnthusiastLeft": (1, 6)}


def test_unassign_storage_unit(api, setup):
    lot = make_lot(api, setup).get_json()
    got = api.patch(
        lot_url(lot["id"]), json={"storage_unit_id": None, "rack_number": None}
    ).get_json()
    assert got["storage_unit"] is None and got["rack_number"] is None


def test_correct_quantity_and_price(api, setup):
    lot = make_lot(api, setup, purchase_price_cents=5000).get_json()
    got = api.patch(
        lot_url(lot["id"]), json={"quantity": 5, "purchase_price_cents": 4800}
    ).get_json()
    assert (got["quantity"], got["purchase_price_cents"]) == (5, 4800)
    assert got["storage_unit"]["id"] == setup["fridge"]  # untouched


def test_quantity_can_be_corrected_to_zero(api, setup):
    lot = make_lot(api, setup).get_json()
    assert api.patch(lot_url(lot["id"]), json={"quantity": 0}).get_json()["quantity"] == 0


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"quantity": None}, "quantity"),
        ({"quantity": -1}, "quantity"),
        ({"storage_unit_id": 999}, "storage_unit_id"),
        ({"wine_id": 5}, "wine_id"),
    ],
)
def test_patch_validation(api, setup, body, field):
    lot = make_lot(api, setup).get_json()
    resp = api.patch(lot_url(lot["id"]), json=body)
    assert resp.status_code == 400
    assert field in resp.get_json()["error"]["details"]["fields"]
    assert api.get(lot_url(lot["id"])).get_json() == lot  # nothing changed


def test_delete_lot(api, setup):
    lot = make_lot(api, setup).get_json()
    assert api.delete(lot_url(lot["id"]), headers=XHR).status_code == 204
    assert api.get(lot_url(lot["id"])).status_code == 404


def test_delete_lot_with_tastings_conflicts(api, setup, session):
    lot = make_lot(api, setup).get_json()
    session.add(TastingEvent(wine_id=setup["wine"], bottle_lot=session.get(BottleLot, lot["id"])))
    session.commit()
    resp = api.delete(lot_url(lot["id"]), headers=XHR)
    assert resp.status_code == 409
    assert resp.get_json()["error"]["details"] == {"tasting_count": 1}
    assert "quantity to 0" in resp.get_json()["error"]["message"]


def test_missing_lot_404(api, setup):
    assert api.get(lot_url(999)).status_code == 404
    assert api.patch(lot_url(999), json={"quantity": 1}).status_code == 404
    assert api.delete(lot_url(999), headers=XHR).status_code == 404


def test_wine_with_lot_cannot_be_deleted_via_api(api, setup):
    make_lot(api, setup)
    assert api.delete(f"/api/v1/wines/{setup['wine']}", headers=XHR).status_code == 409


def test_storage_unit_with_lot_cannot_be_deleted_via_api(api, setup):
    make_lot(api, setup)
    assert api.delete(f"/api/v1/storage-units/{setup['fridge']}", headers=XHR).status_code == 409


def test_requires_login(client, setup):
    assert client.post(lots_url(setup["wine"]), json={"quantity": 1}).status_code == 401


def test_purchase_date_round_trips(api, setup):
    lot = make_lot(api, setup, purchase_date=date(2020, 2, 29).isoformat()).get_json()
    assert lot["purchase_date"] == "2020-02-29"


def test_failed_create_saves_nothing(api, setup):
    resp = api.post(lots_url(setup["wine"]), json={"quantity": 2, "storage_unit_id": 999})
    assert resp.status_code == 400
    assert api.get(f"/api/v1/wines/{setup['wine']}").get_json()["lots"] == []
