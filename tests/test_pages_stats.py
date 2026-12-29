"""Stats (`/stats`): bottles in stock as pies by country and by type."""

import html
import re

from wine.models import BottleLot, Wine
from wine.pages.stats import MAX_COUNTRY_SLICES, Slice, country_slices, lay_out


def text(resp):
    assert resp.status_code == 200
    return re.sub(r"\s+", " ", html.unescape(resp.get_data(as_text=True)))


def add(session, country, wine_type, quantity):
    wine = Wine(producer=f"{country} {wine_type}", wine_type=wine_type, country=country)
    session.add_all([wine, BottleLot(wine=wine, quantity=quantity)])


def test_empty_cellar(auth_client, session):
    body = text(auth_client.get("/stats"))
    assert "No bottles in stock yet." in body
    assert "<svg" not in body


def test_pies_by_country_and_type(auth_client, session):
    add(session, "France", "red", 3)
    add(session, "France", "white", 1)
    add(session, "Spain", "red", 5)
    add(session, "Italy", "rose", 0)  # out of stock: left out
    session.commit()

    body = text(auth_client.get("/stats"))
    assert "9 bottles in stock." in body
    assert body.count('class="pie"') == 2
    # Countries most first; each links to the Cellar filtered to it.
    assert body.index(">Spain<") < body.index(">France<")
    assert '<a href="/?country=Spain">Spain</a>' in body
    assert "Spain: 5 bottles (56%)" in body
    assert "Italy" not in body
    # Types in their fixed order, with the app's type colours.
    assert body.index(">Red<") < body.index(">White<")
    assert '<a href="/?type=red">Red</a>' in body
    assert "var(--type-red)" in body and "Rosé" not in body


def test_single_slice_is_a_full_circle(auth_client, session):
    add(session, "USA", "red", 2)
    session.commit()
    body = text(auth_client.get("/stats"))
    assert body.count("<circle") == 2 and "<path" not in body
    assert "USA: 2 bottles (100%)" in body


def test_small_countries_fold_into_other(app):
    rows = [{"country": f"C{i}", "bottles": 10 - i} for i in range(MAX_COUNTRY_SLICES + 2)]
    with app.test_request_context():
        slices = country_slices(rows)
    assert len(slices) == MAX_COUNTRY_SLICES + 1
    other = slices[-1]
    assert other.label == "Other (2 countries)" and other.href is None
    assert other.bottles == 4 + 3 and other.note == "C6, C7"


def test_one_extra_country_is_not_folded(app):
    rows = [{"country": f"C{i}", "bottles": 1} for i in range(MAX_COUNTRY_SLICES + 1)]
    with app.test_request_context():
        slices = country_slices(rows)
    assert [s.label for s in slices] == [f"C{i}" for i in range(MAX_COUNTRY_SLICES + 1)]


def test_slice_geometry():
    half, quarter, rest = lay_out([Slice("a", 2, ""), Slice("b", 1, ""), Slice("c", 1, "")])
    assert (half.percent, quarter.percent) == ("50%", "25%")
    # Clockwise from 12 o'clock: the half ends at 6 o'clock, the quarter at 9.
    assert half.path == "M0 0L0.00 -100.00A100 100 0 0 1 0.00 100.00Z"
    assert quarter.path.endswith("A100 100 0 0 1 -100.00 0.00Z")
    assert lay_out([Slice("x", 1, ""), Slice("y", 300, "")])[0].percent == "<1%"
