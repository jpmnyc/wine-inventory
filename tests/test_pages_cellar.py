"""The Cellar table and Drink soon (task 10.2), rendered against a fixture cellar."""

import html
import re
from datetime import date, datetime

import pytest

from wine.migrate import upgrade
from wine.models import BottleLot, Capture, StorageUnit, Varietal, Wine, WineVarietal
from wine.pages.cellar import CellarQuery, CellarState

YEAR = date.today().year
HTMX = {"HX-Request": "true", "X-Requested-With": "XMLHttpRequest"}


@pytest.fixture
def app(app):
    upgrade(app)
    return app


@pytest.fixture
def cellar(session):
    fridge, basement = StorageUnit(name="SubZero"), StorageUnit(name="Basement")
    zin, nebbiolo, chardonnay = (Varietal(name=n) for n in ("Zinfandel", "Nebbiolo", "Chardonnay"))
    ridge = Wine(
        producer="Ridge", wine_name="Geyserville", wine_type="red", vintage=YEAR - 5,
        country="USA", region="Sonoma County", drink_from_year=YEAR - 2, drink_to_year=YEAR + 9,
    )  # fmt: skip
    vajra = Wine(
        producer="Vajra", wine_name="Albe", wine_type="red", vintage=YEAR - 7,
        country="Italy", region="Piedmont", drink_from_year=YEAR - 4, drink_to_year=YEAR,
    )  # fmt: skip
    lopez = Wine(
        producer="López de Heredia", wine_name="Tondonia", wine_type="red", vintage=YEAR - 16,
        country="Spain", region="Rioja", drink_from_year=YEAR - 10, drink_to_year=YEAR - 2,
    )  # fmt: skip
    kistler = Wine(
        producer="Kistler", wine_name="Les Noisetiers", wine_type="white", vintage=YEAR - 4,
        country="USA", region="Sonoma Coast", drink_from_year=YEAR + 2, drink_to_year=YEAR + 8,
    )  # fmt: skip
    gone = Wine(producer="Zilliken", wine_type="white", vintage=YEAR - 10, country="Germany")
    session.add_all(
        [fridge, basement, zin, nebbiolo, chardonnay, ridge, vajra, lopez, kistler, gone]
    )
    session.flush()
    session.add_all(
        [
            WineVarietal(wine=ridge, varietal=zin),
            WineVarietal(wine=vajra, varietal=nebbiolo),
            WineVarietal(wine=kistler, varietal=chardonnay),
            BottleLot(
                wine=ridge,
                quantity=3,
                storage_unit=fridge,
                rack_number="3",
                purchase_price_cents=4500,
                unaccounted_qty=1,
            ),  # fmt: skip
            BottleLot(wine=vajra, quantity=1, storage_unit=fridge, rack_number="1"),
            BottleLot(wine=lopez, quantity=1, storage_unit=basement, rack_number="B4"),
            BottleLot(
                wine=kistler,
                quantity=2,
                storage_unit=fridge,
                rack_number="1",
                purchase_price_cents=6000,
            ),  # fmt: skip
            BottleLot(wine=gone, quantity=0, storage_unit=basement),
            Capture(producer="Unknown", quantity=2),
        ]
    )
    session.commit()
    return {
        "fridge": fridge.id,
        "basement": basement.id,
        "zin": zin.id,
        "nebbiolo": nebbiolo.id,
    }


def page(client, url, **kwargs):
    resp = client.get(url, **kwargs)
    assert resp.status_code == 200, resp.get_data(as_text=True)[:500]
    return html.unescape(resp.get_data(as_text=True))


def producers(body):
    return re.findall(r'<span class="producer">([^<]+)</span>', body)


def chip(body, label):
    """The href and count of the chip whose text starts with `label`."""
    m = re.search(
        rf'<a class="chip( on)?" href="([^"]*)"[^>]*>\s*'
        rf'(?:<span class="(?:dot|flag)[^"]*"[^>]*>⚑?</span>)?'
        rf"{re.escape(label)} <span class=\"n\">(\d+)</span>",
        body,
    )
    assert m, f"no chip {label!r}"
    return {"on": bool(m.group(1)), "href": m.group(2), "count": int(m.group(3))}


def totals(body):
    m = re.search(r'<p class="totals">(.*?)</p>', body, re.S)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", m.group(1))).strip()


# --- the table ---------------------------------------------------------------------------


def test_full_page_lists_in_stock_wines_with_totals(auth_client, cellar):
    body = page(auth_client, "/")
    assert body.startswith("<!doctype html>")
    assert producers(body) == ["Kistler", "López de Heredia", "Ridge", "Vajra"]
    assert totals(body).startswith(
        "4 wines 7 bottles $255 at purchase price 1 not found yet + 2 in the Inbox"
    )
    assert "Clear filters" not in body
    ridge = body[body.index(">Ridge<") :]
    assert "Sonoma County" in ridge and "SubZero · 3" in ridge
    assert "+1?" in ridge[: ridge.index("</tr>")]  # one not found
    assert f"{YEAR - 2}–{YEAR + 9}" in ridge and "p-ready" in ridge


def test_wines_and_root_are_the_same_page(auth_client, cellar):
    assert producers(page(auth_client, "/wines")) == producers(page(auth_client, "/"))


def test_htmx_request_gets_only_the_results(auth_client, cellar):
    body = page(auth_client, "/wines?type=white", headers=HTMX)
    assert body.lstrip().startswith('<div id="results"') and "<html" not in body
    assert producers(body) == ["Kistler"]


def test_empty_cellar(auth_client):
    body = page(auth_client, "/")
    assert "No wines yet." in body and totals(body).startswith("0 wines 0 bottles $0")


# --- search ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("q", "expected"),
    [
        ("ridge", ["Ridge"]),
        (f"ridge {YEAR - 5}", ["Ridge"]),  # every word must match: producer + vintage
        (f"ridge {YEAR - 7}", []),
        ("nebbiolo", ["Vajra"]),  # grape
        ("lopez", ["López de Heredia"]),  # accents and case
        ("sonoma", ["Kistler", "Ridge"]),  # region
        ("%", []),
    ],
)
def test_search(auth_client, cellar, q, expected):
    body = page(auth_client, "/wines", query_string={"q": q})
    assert producers(body) == expected
    assert f'value="{q}"' in body  # the box keeps the search


def test_no_match_message(auth_client, cellar):
    body = page(auth_client, "/wines?q=nothing-like-this")
    assert "No wines match." in body and "Clear filters" in body


# --- chips --------------------------------------------------------------------------------


def test_type_chips_filter_and_count_without_their_own_group(auth_client, cellar):
    body = page(auth_client, "/wines?type=white")
    assert producers(body) == ["Kistler"]
    white, red = chip(body, "White"), chip(body, "Red")
    assert white == {"on": True, "href": "/wines", "count": 1}
    # Red still counts its 3 wines, so adding it is a real choice.
    assert red == {"on": False, "href": "/wines?type=red,white", "count": 3}
    assert totals(body).startswith("1 wine 2 bottles $120")
    assert "Clear filters" in body


def test_chip_counts_follow_other_filters(auth_client, cellar):
    body = page(auth_client, f"/wines?unit={cellar['basement']}")
    assert producers(body) == ["López de Heredia"]
    assert chip(body, "Red")["count"] == 1
    assert chip(body, "Past window")["count"] == 1
    assert chip(body, "Basement") == {"on": True, "href": "/wines", "count": 1}
    assert chip(body, "SubZero")["count"] == 3  # its own group isn't filtered by itself


def test_window_chips(auth_client, cellar):
    body = page(auth_client, "/wines?window=past,not_ready")
    assert producers(body) == ["Kistler", "López de Heredia"]
    assert chip(body, "Past window")["on"] and chip(body, "Not yet")["on"]
    assert chip(body, "Drink soon") == {
        "on": False,
        "href": "/wines?window=drink_soon,past,not_ready",
        "count": 1,
    }


def test_selects_for_country_region_and_grape(auth_client, cellar):
    body = page(auth_client, "/wines?country=USA")
    assert producers(body) == ["Kistler", "Ridge"]
    assert '<option value="USA" selected>USA (2)</option>' in body
    assert '<option value="Spain">Spain (1)</option>' in body  # other countries still offered
    assert '<option value="Sonoma Coast">Sonoma Coast (1)</option>' in body  # regions appear

    assert producers(page(auth_client, "/wines?country=usa&region=sonoma coast")) == ["Kistler"]
    assert producers(page(auth_client, "/wines?region=Rioja")) == producers(
        page(auth_client, "/wines")
    )  # a region without a country is ignored
    body = page(auth_client, f"/wines?grape={cellar['zin']}")
    assert producers(body) == ["Ridge"]
    assert f'<option value="{cellar["zin"]}" selected>Zinfandel (1)</option>' in body


def test_show_wines_with_no_bottles(auth_client, cellar):
    body = page(auth_client, "/wines?stock=any")
    assert "Zilliken" in producers(body)
    assert re.search(r'<tr data-href="/wines/\d+" class="zero">', body)
    assert 'value="any" form="cellar-search"\n             checked' in body


# --- sorting --------------------------------------------------------------------------------


def test_sort_headers(auth_client, cellar):
    body = page(auth_client, "/wines?sort=-vintage")
    assert producers(body) == ["Kistler", "Ridge", "Vajra", "López de Heredia"]
    assert 'aria-sort="descending"' in body
    assert '<a href="/wines?sort=vintage">Vintage<span class="arrow">↓</span>' in body
    assert '<a href="/wines?sort=-value">Value' in body  # numbers start biggest-first
    assert '<a href="/wines?sort=region">Region' in body

    assert producers(page(auth_client, "/wines?sort=-bottles"))[0] == "Ridge"
    assert producers(page(auth_client, "/wines?sort=region")) == [
        "Vajra",  # Piedmont
        "López de Heredia",  # Rioja
        "Kistler",  # Sonoma Coast
        "Ridge",  # Sonoma County
    ]


def test_sort_and_filters_combine_in_links(auth_client, cellar):
    body = page(auth_client, "/wines?type=red&sort=-value")
    assert chip(body, "White")["href"] == "/wines?type=red,white&sort=-value"
    assert '<a class="clear" href="/wines?sort=-value">Clear filters</a>' in body


# --- Drink soon ------------------------------------------------------------------------------


def test_drink_soon_presets_the_window(auth_client, cellar):
    body = page(auth_client, "/drink-soon")
    assert producers(body) == ["López de Heredia", "Vajra"]
    assert "<title>Drink soon · CruControl</title>" in body
    assert chip(body, "Drink soon")["on"] and chip(body, "Past window")["on"]
    assert "Clear filters" not in body  # the preset isn't a filter you added
    # Turning one off, then the other: the URL says so explicitly.
    assert chip(body, "Drink soon")["href"] == "/drink-soon?window=past"
    only_past = page(auth_client, "/drink-soon?window=past")
    assert chip(only_past, "Past window")["href"] == "/drink-soon?window=any"
    assert len(producers(page(auth_client, "/drink-soon?window=any"))) == 4


# --- the URL is the state -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "args",
    [
        {},
        {"q": "ridge 2021"},
        {"type": "red,white", "sort": "-vintage"},
        {"window": "drink_soon,past", "unit": "2", "stock": "any"},
        {"country": "USA", "region": "Sonoma", "grape": "7"},
        {"window": "any"},
    ],
)
def test_state_round_trips_through_the_url(args):
    state = CellarState.from_query("/wines", (), CellarQuery.model_validate(args))
    if args.get("window") == "any":
        args = {}  # "any" is already the Cellar's default: no need to say it
    assert state.args() == args


def test_canonical_order_in_urls():
    state = CellarState.from_query(
        "/drink-soon",
        ("drink_soon", "past"),
        CellarQuery(type="white,red", window="past,drink_soon"),
    )
    assert state.args() == {"type": "red,white"}  # window = the page default


def test_bad_parameter_is_a_400_page(auth_client, cellar):
    resp = auth_client.get("/wines?type=purple")
    assert resp.status_code == 400 and resp.mimetype == "text/html"


def test_unknown_parameters_are_ignored(auth_client, cellar):
    assert len(producers(page(auth_client, "/wines?utm_source=x"))) == 4


def test_drink_soon_tab_and_rows_link_to_wines(auth_client, cellar):
    body = page(auth_client, "/drink-soon")
    assert '<a href="/drink-soon" aria-current="page">' in body
    assert re.search(r'<tr data-href="/wines/\d+">', body)


# --- flagged for follow-up ---------------------------------------------------------------


def test_flagged_chip_filters_to_flagged_wines(auth_client, session, cellar):
    assert "Flagged" not in page(auth_client, "/wines")  # no chip until a wine is flagged
    kistler = session.query(Wine).filter_by(producer="Kistler").one()
    kistler.follow_up_at = datetime(2026, 11, 29)
    session.commit()

    body = page(auth_client, "/wines")
    assert chip(body, "Flagged") == {"on": False, "href": "/wines?flagged=1", "count": 1}
    assert body.count('title="Flagged for follow-up"') == 1  # the row's marker

    body = page(auth_client, "/wines?flagged=1")
    assert producers(body) == ["Kistler"]
    assert chip(body, "Flagged") == {"on": True, "href": "/wines", "count": 1}
    assert chip(body, "White")["count"] == 1 and "Clear filters" in body
    # Its count follows the other filters; at none it hides.
    assert 'aria-label="Follow up"' not in page(auth_client, "/wines?type=red")
