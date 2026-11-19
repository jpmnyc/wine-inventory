import pytest

from wine.models import BottleLot, StorageUnit, Varietal, Wine, WineVarietal

XHR = {"X-Requested-With": "XMLHttpRequest"}
KINDS = {
    "varietals": {"model": Varietal, "usage": {"wine_count": 0}},
    "storage-units": {
        "model": StorageUnit,
        "usage": {"lot_count": 0, "bottle_count": 0, "inbox_bottle_count": 0},
    },
}


@pytest.fixture(params=list(KINDS))
def kind(request):
    return request.param


def url(kind, id_=None):
    return f"/api/v1/{kind}" + (f"/{id_}" if id_ is not None else "")


def create(api, kind, name):
    return api.post(url(kind), json={"name": name})


def test_create_get_list_rename_delete(api, kind):
    resp = create(api, kind, "  Wine   Enthusiast ")
    assert resp.status_code == 201
    item = resp.get_json()
    assert item == {"id": item["id"], "name": "Wine Enthusiast", **KINDS[kind]["usage"]}

    assert api.get(url(kind, item["id"])).get_json() == item

    listing = api.get(url(kind)).get_json()
    assert listing == {"items": [item], "total": 1, "limit": 50, "offset": 0}

    resp = api.patch(url(kind, item["id"]), json={"name": "SubZero"})
    assert resp.status_code == 200
    assert resp.get_json()["name"] == "SubZero"

    assert api.delete(url(kind, item["id"]), headers=XHR).status_code == 204
    assert api.get(url(kind, item["id"])).status_code == 404


def test_list_sorted_by_name_case_insensitively(api, kind):
    for name in ["merlot", "Barbera", "Zinfandel", "cabernet"]:
        create(api, kind, name)
    names = [i["name"] for i in api.get(url(kind)).get_json()["items"]]
    assert names == ["Barbera", "cabernet", "merlot", "Zinfandel"]


def test_list_filter_q(api, kind):
    for name in ["Cabernet Sauvignon", "Cabernet Franc", "Merlot", "100%_Thing"]:
        create(api, kind, name)
    names = [
        i["name"] for i in api.get(url(kind), query_string={"q": "CABERNET"}).get_json()["items"]
    ]
    assert names == ["Cabernet Franc", "Cabernet Sauvignon"]
    # LIKE wildcards in q are matched literally
    assert [
        i["name"] for i in api.get(url(kind), query_string={"q": "%_"}).get_json()["items"]
    ] == ["100%_Thing"]
    assert api.get(url(kind), query_string={"q": "_"}).get_json()["total"] == 1


def test_pagination(api, kind):
    for i in range(5):
        create(api, kind, f"Item {i}")
    page = api.get(url(kind), query_string={"limit": 2, "offset": 3}).get_json()
    assert [i["name"] for i in page["items"]] == ["Item 3", "Item 4"]
    assert page["total"] == 5
    assert (page["limit"], page["offset"]) == (2, 3)


@pytest.mark.parametrize(
    ("args", "field"),
    [
        ({"limit": 0}, "limit"),
        ({"limit": 201}, "limit"),
        ({"limit": "x"}, "limit"),
        ({"offset": -1}, "offset"),
    ],
)
def test_bad_pagination_args(api, kind, args, field):
    resp = api.get(url(kind), query_string=args)
    assert resp.status_code == 400
    assert list(resp.get_json()["error"]["details"]["fields"]) == [field]


@pytest.mark.parametrize("dupe", ["merlot", "MERLOT", " Merlot "])
def test_duplicate_create_conflicts(api, kind, dupe):
    first = create(api, kind, "Merlot").get_json()
    resp = create(api, kind, dupe)
    assert resp.status_code == 409
    assert resp.get_json()["error"]["details"] == {"existing_id": first["id"]}


def test_non_ascii_names_returned_unescaped(api, kind):
    resp = create(api, kind, "Grüner Veltliner")
    assert "Grüner" in resp.get_data(as_text=True)


def test_duplicate_non_ascii_case_conflicts(api, kind):
    create(api, kind, "Grüner Veltliner")
    resp = create(api, kind, "GRÜNER VELTLINER")
    assert resp.status_code == 409


def test_rename_to_existing_name_conflicts(api, kind):
    create(api, kind, "Merlot")
    other = create(api, kind, "Malbec").get_json()
    assert api.patch(url(kind, other["id"]), json={"name": "MERLOT"}).status_code == 409


def test_rename_changing_only_case_allowed(api, kind):
    item = create(api, kind, "merlot").get_json()
    resp = api.patch(url(kind, item["id"]), json={"name": "Merlot"})
    assert resp.status_code == 200
    assert resp.get_json()["name"] == "Merlot"


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"name": "   "}, "name"),
        ({"name": "x" * 101}, "name"),
        ({"name": 42}, "name"),
        ({}, "name"),
        ({"name": "Ok", "extra": 1}, "extra"),
    ],
)
def test_invalid_bodies(api, kind, body, field):
    resp = api.post(url(kind), json=body)
    assert resp.status_code == 400
    assert resp.get_json()["error"]["code"] == "validation_error"
    assert field in resp.get_json()["error"]["details"]["fields"]


def test_non_object_body(api, kind):
    resp = api.post(url(kind), json=["Merlot"])
    assert resp.status_code == 400
    assert resp.get_json()["error"]["details"]["fields"] == {"body": "must be a JSON object"}


def test_missing_ids_are_404(api, kind):
    assert api.get(url(kind, 999)).status_code == 404
    assert api.patch(url(kind, 999), json={"name": "X"}).status_code == 404
    resp = api.delete(url(kind, 999), headers=XHR)
    assert resp.status_code == 404
    assert resp.get_json()["error"]["details"]["id"] == 999


def test_requires_login(client, migrated_app, kind):
    assert client.get(url(kind)).status_code == 401


# --- in-use rules ---------------------------------------------------------------


def test_varietal_in_use_cannot_be_deleted(api, session):
    grape = api.post(url("varietals"), json={"name": "Syrah"}).get_json()
    wine = Wine(country="France", producer="Jamet", wine_type="red")
    wine.varietals = [WineVarietal(varietal_id=grape["id"])]
    session.add(wine)
    session.commit()

    assert api.get(url("varietals", grape["id"])).get_json()["wine_count"] == 1
    resp = api.delete(url("varietals", grape["id"]), headers=XHR)
    assert resp.status_code == 409
    assert resp.get_json()["error"]["details"] == {"wine_count": 1}
    assert "1 wine " in resp.get_json()["error"]["message"]


def test_storage_unit_in_use_cannot_be_deleted(api, session):
    unit = api.post(url("storage-units"), json={"name": "SubZero"}).get_json()
    wine = Wine(country="France", producer="Ridge", wine_type="red")
    session.add_all(
        [
            wine,
            BottleLot(wine=wine, quantity=6, storage_unit_id=unit["id"]),
            BottleLot(wine=wine, quantity=0, storage_unit_id=unit["id"]),  # empty still counts
        ]
    )
    session.commit()

    got = api.get(url("storage-units", unit["id"])).get_json()
    assert (got["lot_count"], got["bottle_count"]) == (2, 6)
    resp = api.delete(url("storage-units", unit["id"]), headers=XHR)
    assert resp.status_code == 409
    assert resp.get_json()["error"]["details"] == {"lot_count": 2}
    assert "2 lots" in resp.get_json()["error"]["message"]


def test_usage_counts_in_list(api, session):
    a = api.post(url("varietals"), json={"name": "Syrah"}).get_json()
    api.post(url("varietals"), json={"name": "Grenache"})
    for producer in ["One", "Two"]:
        w = Wine(country="France", producer=producer, wine_type="red")
        w.varietals = [WineVarietal(varietal_id=a["id"])]
        session.add(w)
    session.commit()
    counts = {i["name"]: i["wine_count"] for i in api.get(url("varietals")).get_json()["items"]}
    assert counts == {"Grenache": 0, "Syrah": 2}
