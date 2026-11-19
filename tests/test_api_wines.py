from datetime import date

import pytest

from wine.models import BottleLot, StorageUnit, TastingEvent, Varietal, Wine

XHR = {"X-Requested-With": "XMLHttpRequest"}
WINES = "/api/v1/wines"


@pytest.fixture
def grapes(session):
    names = ["Cabernet Sauvignon", "Merlot", "Cabernet Franc", "Petit Verdot"]
    objs = [Varietal(name=n) for n in names]
    session.add_all(objs)
    session.commit()
    return {o.name: o.id for o in objs}


def create(api, **fields):
    body = {"producer": "Château Test", "wine_type": "red", "country": "France", **fields}
    return api.post(WINES, json=body)


def blend_of(wine_json):
    return [(v["name"], v["percentage"]) for v in wine_json["varietals"]]


# --- create / read -------------------------------------------------------------


def test_create_full_wine(api, grapes):
    resp = create(
        api,
        wine_name="Grand Vin",
        vintage=2016,
        region="Pauillac",
        country="France",
        abv=13.5,
        volume_ml=1500,
        drink_from_year=2026,
        drink_to_year=2045,
        barcode="3760000000001",
        notes="Magnum",
        varietals=[
            {"varietal_id": grapes["Cabernet Sauvignon"], "percentage": 75},
            {"varietal_id": grapes["Merlot"], "percentage": 20.5},
            {"varietal_id": grapes["Petit Verdot"]},
        ],
    )
    assert resp.status_code == 201, resp.get_json()
    w = resp.get_json()
    assert w["producer"] == "Château Test"
    assert w["wine_type"] == "red"
    assert w["volume_ml"] == 1500
    assert w["drink_status"] == "ready"
    assert w["bottles_on_hand"] == 0
    assert w["lots"] == [] and w["tastings"] == []
    assert blend_of(w) == [
        ("Cabernet Sauvignon", 75.0),
        ("Merlot", 20.5),
        ("Petit Verdot", None),
    ]
    assert w["created_at"].endswith("Z")
    assert api.get(f"{WINES}/{w['id']}").get_json() == w


def test_create_minimal_wine_defaults(api):
    w = create(api).get_json()
    assert w["vintage"] is None
    assert w["volume_ml"] == 750
    assert w["drink_status"] == "unknown"
    assert w["varietals"] == []


def test_detail_includes_lots_tastings_and_bottle_count(api, session):
    w = create(api, vintage=2015, drink_from_year=2020, drink_to_year=date.today().year).get_json()
    fridge = StorageUnit(name="SubZero")
    wine = session.get(Wine, w["id"])
    lot1 = BottleLot(
        wine=wine,
        quantity=4,
        purchase_price_cents=4500,
        purchase_date=date(2023, 5, 1),
        storage_unit=fridge,
        rack_number="2",
    )
    lot2 = BottleLot(wine=wine, quantity=2)
    session.add_all([fridge, lot1, lot2])
    session.flush()
    session.add_all(
        [
            TastingEvent(wine=wine, bottle_lot=lot1, date=date(2024, 1, 1), rating=4),
            TastingEvent(wine=wine, date=date(2025, 1, 1), rating=4.5, notes="Better"),
        ]
    )
    session.commit()

    got = api.get(f"{WINES}/{w['id']}").get_json()
    assert got["bottles_on_hand"] == 6
    assert got["drink_status"] == "drink_soon"
    assert got["lots"][0] == {
        "id": lot1.id,
        "quantity": 4,
        "purchase_date": "2023-05-01",
        "purchase_price_cents": 4500,
        "purchase_source": None,
        "storage_unit": {"id": fridge.id, "name": "SubZero"},
        "rack_number": "2",
        "added_at": got["lots"][0]["added_at"],
        "unaccounted_qty": 0,
        "unaccounted_since": None,
    }
    assert got["lots"][1]["storage_unit"] is None
    assert [(t["date"], t["rating"]) for t in got["tastings"]] == [
        ("2025-01-01", 4.5),
        ("2024-01-01", 4.0),
    ]
    assert got["tastings"][1]["bottle_lot_id"] == lot1.id


# --- validation ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"wine_type": "red", "country": "France"}, "producer"),
        ({"country": "France", "producer": "X"}, "wine_type"),
        ({"country": "France", "producer": "   ", "wine_type": "red"}, "producer"),
        ({"country": "France", "producer": "X", "wine_type": "orange"}, "wine_type"),
        ({"country": "France", "producer": "X", "wine_type": "red", "vintage": 1700}, "vintage"),
        ({"country": "France", "producer": "X", "wine_type": "red", "vintage": "2016"}, "vintage"),
        ({"country": "France", "producer": "X", "wine_type": "red", "vintage": True}, "vintage"),
        ({"country": "France", "producer": "X", "wine_type": "red", "abv": 101}, "abv"),
        ({"country": "France", "producer": "X", "wine_type": "red", "volume_ml": 0}, "volume_ml"),
        ({"country": "France", "producer": "X", "wine_type": "red", "barcode": "12-34"}, "barcode"),
        (
            {
                "country": "France",
                "producer": "X",
                "wine_type": "red",
                "drink_from_year": 2030,
                "drink_to_year": 2020,
            },
            "drink_from_year",
        ),
        (
            {
                "country": "France",
                "producer": "X",
                "wine_type": "red",
                "label_photo_path": "/etc/passwd",
            },
            "label_photo_path",
        ),
        ({"country": "France", "producer": "X", "wine_type": "red", "id": 5}, "id"),
        ({"producer": "X", "wine_type": "red"}, "country"),
        ({"country": "  ", "producer": "X", "wine_type": "red"}, "country"),
        ({"country": None, "producer": "X", "wine_type": "red"}, "country"),
    ],
)
def test_create_validation(api, body, field):
    resp = api.post(WINES, json=body)
    assert resp.status_code == 400, resp.get_json()
    assert field in resp.get_json()["error"]["details"]["fields"]


def test_unknown_varietal_rejected(api, grapes):
    resp = create(api, varietals=[{"varietal_id": grapes["Merlot"]}, {"varietal_id": 999}])
    assert resp.status_code == 400
    assert resp.get_json()["error"]["details"]["fields"] == {
        "varietals.1.varietal_id": "unknown varietal"
    }


def test_blend_over_100_rejected(api, grapes):
    resp = create(
        api,
        varietals=[
            {"varietal_id": grapes["Merlot"], "percentage": 60},
            {"varietal_id": grapes["Cabernet Franc"], "percentage": 50},
        ],
    )
    assert resp.status_code == 400
    assert "varietals" in resp.get_json()["error"]["details"]["fields"]


def test_duplicate_varietal_rejected(api, grapes):
    m = grapes["Merlot"]
    resp = create(api, varietals=[{"varietal_id": m}, {"varietal_id": m}])
    assert resp.status_code == 400
    assert "twice" in resp.get_json()["error"]["details"]["fields"]["varietals"]


@pytest.mark.parametrize("pct", [0, -1, 100.5])
def test_percentage_range(api, grapes, pct):
    resp = create(api, varietals=[{"varietal_id": grapes["Merlot"], "percentage": pct}])
    assert resp.status_code == 400
    assert "percentage" in resp.get_json()["error"]["details"]["fields"]


def test_nothing_saved_when_create_fails(api, session, grapes):
    create(api, varietals=[{"varietal_id": 999}])
    assert session.query(Wine).count() == 0


# --- update -------------------------------------------------------------------


def test_patch_changes_only_given_fields(api):
    w = create(api, wine_name="Grand Vin", vintage=2016, region="Pauillac").get_json()
    resp = api.patch(f"{WINES}/{w['id']}", json={"vintage": 2018, "region": None})
    assert resp.status_code == 200
    got = resp.get_json()
    assert (got["vintage"], got["region"], got["wine_name"]) == (2018, None, "Grand Vin")
    assert got["updated_at"] >= w["updated_at"]


def test_patch_cannot_null_required_fields(api):
    w = create(api).get_json()
    for field in ["producer", "wine_type", "country"]:
        resp = api.patch(f"{WINES}/{w['id']}", json={field: None})
        assert resp.status_code == 400
        assert field in resp.get_json()["error"]["details"]["fields"]


def test_patch_replaces_blend(api, grapes):
    w = create(
        api,
        varietals=[
            {"varietal_id": grapes["Cabernet Sauvignon"], "percentage": 60},
            {"varietal_id": grapes["Merlot"], "percentage": 40},
        ],
    ).get_json()
    # Keep Merlot (same primary key, new percentage and position), drop Cab, add CF.
    resp = api.patch(
        f"{WINES}/{w['id']}",
        json={
            "varietals": [
                {"varietal_id": grapes["Merlot"], "percentage": 70},
                {"varietal_id": grapes["Cabernet Franc"], "percentage": 30},
            ]
        },
    )
    assert resp.status_code == 200, resp.get_json()
    assert blend_of(resp.get_json()) == [("Merlot", 70.0), ("Cabernet Franc", 30.0)]


def test_patch_without_varietals_keeps_blend(api, grapes):
    w = create(api, varietals=[{"varietal_id": grapes["Merlot"]}]).get_json()
    got = api.patch(f"{WINES}/{w['id']}", json={"notes": "hi"}).get_json()
    assert blend_of(got) == [("Merlot", None)]


@pytest.mark.parametrize("clear", [[], None])
def test_patch_clears_blend(api, grapes, clear):
    w = create(api, varietals=[{"varietal_id": grapes["Merlot"]}]).get_json()
    got = api.patch(f"{WINES}/{w['id']}", json={"varietals": clear}).get_json()
    assert got["varietals"] == []


def test_failed_patch_changes_nothing(api, grapes):
    w = create(api, vintage=2016, varietals=[{"varietal_id": grapes["Merlot"]}]).get_json()
    resp = api.patch(
        f"{WINES}/{w['id']}", json={"vintage": 2019, "varietals": [{"varietal_id": 999}]}
    )
    assert resp.status_code == 400
    got = api.get(f"{WINES}/{w['id']}").get_json()
    assert got["vintage"] == 2016
    assert blend_of(got) == [("Merlot", None)]


def test_patch_cross_field_check_uses_stored_values(api):
    w = create(api, drink_from_year=2025, drink_to_year=2030).get_json()
    resp = api.patch(f"{WINES}/{w['id']}", json={"drink_to_year": 2020})
    assert resp.status_code == 400
    assert "drink_from_year" in resp.get_json()["error"]["details"]["fields"]


def test_drink_status_follows_patch(api):
    w = create(api).get_json()
    got = api.patch(f"{WINES}/{w['id']}", json={"drink_to_year": 2001}).get_json()
    assert got["drink_status"] == "past"


# --- delete / missing ---------------------------------------------------------


def test_delete_wine_without_history(api, grapes):
    w = create(api, varietals=[{"varietal_id": grapes["Merlot"]}]).get_json()
    assert api.delete(f"{WINES}/{w['id']}", headers=XHR).status_code == 204
    assert api.get(f"{WINES}/{w['id']}").status_code == 404
    # the grape itself is untouched and no longer in use
    assert api.get(f"/api/v1/varietals/{grapes['Merlot']}").get_json()["wine_count"] == 0


def test_delete_wine_with_lots_or_tastings_conflicts(api, session):
    w = create(api).get_json()
    wine = session.get(Wine, w["id"])
    session.add_all([BottleLot(wine=wine, quantity=1), TastingEvent(wine=wine)])
    session.commit()
    resp = api.delete(f"{WINES}/{w['id']}", headers=XHR)
    assert resp.status_code == 409
    assert resp.get_json()["error"]["details"] == {"lot_count": 1, "tasting_count": 1}


def test_missing_wine_404(api):
    assert api.get(f"{WINES}/999").status_code == 404
    assert api.patch(f"{WINES}/999", json={"notes": "x"}).status_code == 404
    assert api.delete(f"{WINES}/999", headers=XHR).status_code == 404


def test_requires_login(client, migrated_app):
    assert client.post(WINES, json={"producer": "X", "wine_type": "red"}).status_code == 401
