from datetime import date

import pytest
from sqlalchemy import event, select

from wine.db import get_engine
from wine.models import BottleLot, StorageUnit, Varietal, Wine, WineVarietal
from wine.services.drink_window import DrinkStatus, drink_status
from wine.services.inventory import drink_status_condition

WINES = "/api/v1/wines"
Y = date.today().year


@pytest.fixture
def cellar(session):
    """A small cellar covering every filter dimension."""
    fridge, rack = StorageUnit(name="SubZero"), StorageUnit(name="Rack")
    syrah, cab, merlot = (
        Varietal(name="Syrah"),
        Varietal(name="Cabernet Sauvignon"),
        Varietal(name="Merlot"),
    )
    session.add_all([fridge, rack, syrah, cab, merlot])
    session.flush()

    def wine(producer, wine_type, vintage=None, lots=(), grapes=(), **kw):
        w = Wine(producer=producer, wine_type=wine_type, vintage=vintage, **kw)
        w.varietals = [WineVarietal(varietal=g, position=i) for i, g in enumerate(grapes)]
        session.add(w)
        session.flush()
        for qty, unit, rack_no, price in lots:
            session.add(
                BottleLot(
                    wine_id=w.id,
                    quantity=qty,
                    storage_unit=unit,
                    rack_number=rack_no,
                    purchase_price_cents=price,
                )
            )
        return w

    w = {
        "montrose": wine(
            "Château Montrose",
            "red",
            2010,
            lots=[(6, fridge, "1", 15_000), (2, fridge, "1", 16_000), (1, rack, "B", None)],
            grapes=[cab, merlot],
            region="Saint-Estèphe",
            country="France",
            drink_from_year=Y - 5,
            drink_to_year=Y + 20,
        ),
        "jamet": wine(
            "Jamet",
            "red",
            2015,
            lots=[(3, rack, "A", 9_000)],
            grapes=[syrah],
            region="Côte-Rôtie",
            country="France",
            drink_from_year=Y - 2,
            drink_to_year=Y + 1,
        ),
        "ridge": wine(
            "Ridge",
            "red",
            2019,
            lots=[(4, fridge, "2", 20_000)],
            grapes=[cab],
            region="Santa Cruz Mountains",
            country="USA",
            drink_from_year=Y + 3,
            drink_to_year=Y + 25,
        ),
        "krug": wine(
            "Krug",
            "sparkling",
            None,
            lots=[(2, fridge, "3", 25_000)],
            region="Champagne",
            country="France",
        ),
        "dauvissat": wine(
            "Dauvissat",
            "white",
            2012,
            lots=[(0, fridge, "4", 8_000)],  # finished
            region="Chablis",
            country="France",
            drink_from_year=Y - 6,
            drink_to_year=Y - 1,
        ),
        "old_rioja": wine(
            "López de Heredia",
            "red",
            2001,
            lots=[(1, None, None, 6_000)],
            region="Rioja",
            country="Spain",
            drink_to_year=Y - 2,
        ),
    }
    session.commit()
    ids = {k: v.id for k, v in w.items()}
    ids.update(fridge=fridge.id, rack=rack.id, syrah=syrah.id, cab=cab.id)
    return ids


def names(api, **params):
    resp = api.get(WINES, query_string=params)
    assert resp.status_code == 200, resp.get_json()
    return [i["producer"] for i in resp.get_json()["items"]]


# --- default listing ----------------------------------------------------------


def test_default_lists_in_stock_wines_by_producer(api, cellar):
    assert names(api) == ["Château Montrose", "Jamet", "Krug", "López de Heredia", "Ridge"]


def test_item_shape(api, cellar):
    item = next(
        i for i in api.get(WINES).get_json()["items"] if i["producer"] == "Château Montrose"
    )
    assert item["bottles_on_hand"] == 9
    assert item["value_cents"] == 6 * 15_000 + 2 * 16_000  # unpriced lot counts as 0
    assert item["varietals"] == ["Cabernet Sauvignon", "Merlot"]
    assert item["drink_status"] == "ready"
    assert item["created_at"].endswith("Z")
    # two lots in the same fridge + rack are merged; storage units sorted by name
    assert item["locations"] == [
        {"storage_unit": {"id": cellar["rack"], "name": "Rack"}, "rack_number": "B", "quantity": 1},
        {
            "storage_unit": {"id": cellar["fridge"], "name": "SubZero"},
            "rack_number": "1",
            "quantity": 8,
        },
    ]


def test_unassigned_location_listed_last(api, cellar):
    item = next(
        i for i in api.get(WINES).get_json()["items"] if i["producer"] == "López de Heredia"
    )
    assert item["locations"] == [{"storage_unit": None, "rack_number": None, "quantity": 1}]


# --- filters ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"in_stock": "false"}, ["Dauvissat"]),
        ({"in_stock": "any", "type": "white"}, ["Dauvissat"]),
        ({"type": "sparkling"}, ["Krug"]),
        ({"type": "sparkling,white", "in_stock": "any"}, ["Dauvissat", "Krug"]),
        ({"country": "usa"}, ["Ridge"]),
        ({"country": "Spain"}, ["López de Heredia"]),
        ({"region": "cote-rotie"}, ["Jamet"]),  # accent- and case-insensitive
        ({"q": "chateau"}, ["Château Montrose"]),
        ({"q": "LOPEZ"}, ["López de Heredia"]),
        ({"q": "santa cruz"}, ["Ridge"]),  # matches region
        ({"q": "spain"}, ["López de Heredia"]),  # matches country
        ({"q": "%"}, []),  # wildcards are literal
        ({"q": "syrah"}, ["Jamet"]),  # matches a grape
        ({"q": "jamet 2015"}, ["Jamet"]),  # every word must match: producer + vintage
        ({"q": "jamet 2010"}, []),
        ({"q": "france merlot"}, ["Château Montrose"]),
        ({"vintage_min": 2012}, ["Jamet", "Ridge"]),  # NV excluded once a bound is set
        ({"vintage_max": 2010}, ["Château Montrose", "López de Heredia"]),
        ({"vintage_min": 2010, "vintage_max": 2015}, ["Château Montrose", "Jamet"]),
        ({"drink_status": "not_ready"}, ["Ridge"]),
        ({"drink_status": "drink_soon"}, ["Jamet"]),
        ({"drink_status": "past"}, ["López de Heredia"]),
        ({"drink_status": "past", "in_stock": "any"}, ["Dauvissat", "López de Heredia"]),
        ({"drink_status": "unknown"}, ["Krug"]),
        ({"drink_status": "ready"}, ["Château Montrose"]),
        ({"drink_status": "drink_soon,past"}, ["Jamet", "López de Heredia"]),
        ({"type": "red", "country": "France"}, ["Château Montrose", "Jamet"]),
        ({"type": "red", "country": "France", "drink_status": "drink_soon"}, ["Jamet"]),
    ],
)
def test_filters(api, cellar, params, expected):
    assert names(api, **params) == expected


def test_filter_by_varietal(api, cellar):
    assert names(api, varietal_id=cellar["cab"]) == ["Château Montrose", "Ridge"]
    assert names(api, varietal_id=cellar["syrah"]) == ["Jamet"]


def test_filter_by_storage_unit_counts_only_stocked_lots(api, cellar):
    # Dauvissat's empty lot is in the fridge but shouldn't show up, even with in_stock=any.
    assert names(api, storage_unit_id=cellar["fridge"], in_stock="any") == [
        "Château Montrose",
        "Krug",
        "Ridge",
    ]
    assert names(api, storage_unit_id=cellar["rack"]) == ["Château Montrose", "Jamet"]


def test_total_reflects_filters_not_page(api, cellar):
    body = api.get(WINES, query_string={"type": "red", "limit": 2}).get_json()
    assert body["total"] == 4
    assert len(body["items"]) == 2


@pytest.mark.parametrize(
    ("params", "field"),
    [
        ({"type": "orange"}, "type.0"),
        ({"drink_status": "soonish"}, "drink_status.0"),
        ({"in_stock": "maybe"}, "in_stock"),
        ({"sort": "price"}, "sort"),
        ({"vintage_min": "old"}, "vintage_min"),
        ({"colour": "red"}, "colour"),  # typo'd parameter isn't silently ignored
        ({"limit": 0}, "limit"),
    ],
)
def test_bad_query_params(api, cellar, params, field):
    resp = api.get(WINES, query_string=params)
    assert resp.status_code == 400
    assert field in resp.get_json()["error"]["details"]["fields"]


# --- sorting ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sort", "expected"),
    [
        ("producer", ["Château Montrose", "Jamet", "Krug", "López de Heredia", "Ridge"]),
        ("-producer", ["Ridge", "López de Heredia", "Krug", "Jamet", "Château Montrose"]),
        ("vintage", ["López de Heredia", "Château Montrose", "Jamet", "Ridge", "Krug"]),  # NV last
        ("-vintage", ["Ridge", "Jamet", "Château Montrose", "López de Heredia", "Krug"]),
        ("drink_to", ["López de Heredia", "Jamet", "Château Montrose", "Ridge", "Krug"]),
        ("-value", ["Château Montrose", "Ridge", "Krug", "Jamet", "López de Heredia"]),
        ("value", ["López de Heredia", "Jamet", "Krug", "Ridge", "Château Montrose"]),
    ],
)
def test_sort(api, cellar, sort, expected):
    assert names(api, sort=sort) == expected


def test_sort_by_bottles_and_region(api, cellar):
    assert names(api, sort="-bottles")[0] == "Château Montrose"  # 9 bottles
    by_region = names(api, sort="region")
    assert by_region[0] == "Krug"  # Champagne
    assert by_region.index("Jamet") < by_region.index("Château Montrose")  # Côte… < Saint…
    assert by_region[-1] == "Ridge"  # Santa Cruz Mountains


def test_sort_added_newest_first(api, cellar, session):
    session.get(Wine, cellar["jamet"]).created_at = session.get(
        Wine, cellar["jamet"]
    ).created_at.replace(year=Y + 1)
    session.commit()
    assert names(api, sort="-added")[0] == "Jamet"
    assert names(api, sort="added")[-1] == "Jamet"


# --- performance ----------------------------------------------------------------


def test_query_count_is_bounded(api, migrated_app, session):
    unit = StorageUnit(name="Big Fridge")
    grape = Varietal(name="Gamay")
    session.add_all([unit, grape])
    for i in range(30):
        w = Wine(country="France", producer=f"Producer {i:02d}", wine_type="red", vintage=1990 + i)
        w.varietals = [WineVarietal(varietal=grape)]
        session.add(w)
        session.flush()
        session.add_all([BottleLot(wine_id=w.id, quantity=2, storage_unit=unit) for _ in range(3)])
    session.commit()

    statements = []
    engine = get_engine(migrated_app)
    listener = lambda *args: statements.append(args[2])  # noqa: E731
    event.listen(engine, "before_cursor_execute", listener)
    try:
        body = api.get(WINES, query_string={"limit": 30}).get_json()
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    assert len(body["items"]) == 30
    assert all(i["varietals"] == ["Gamay"] for i in body["items"])
    # settings + count + page + blends + lots + inbox total: fixed, not one per wine
    assert len(statements) <= 6, statements


# --- SQL drink-status filter matches the Python rules -------------------------


def test_sql_drink_status_matches_python(session):
    today = date(2026, 6, 15)
    years = [None, 2020, 2025, 2026, 2027, 2028, 2030]
    combos = [(f, t) for f in years for t in years if f is None or t is None or f <= t]
    for i, (f, t) in enumerate(combos):
        session.add(
            Wine(
                country="France",
                producer=f"W{i}",
                wine_type="red",
                drink_from_year=f,
                drink_to_year=t,
            )
        )
    session.commit()

    for status in DrinkStatus:
        for soon in (0, 1, 2):
            in_sql = {
                (w.drink_from_year, w.drink_to_year)
                for w in session.scalars(
                    select(Wine).where(drink_status_condition(status, today, soon))
                )
            }
            in_python = {c for c in combos if drink_status(*c, today, soon) is status}
            assert in_sql == in_python, (status, soon)
