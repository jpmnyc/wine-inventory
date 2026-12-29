"""A wine's country comes from the country list (wine/services/countries.py)."""

import html
import re
import sqlite3

import pytest
from alembic import command
from sqlalchemy import select

from wine.db import db_path
from wine.migrate import alembic_config
from wine.models import Country, Wine
from wine.services.countries import countries_for_picking, resolve_country
from wine.validation import ValidationError

HTMX = {"HX-Request": "true", "X-Requested-With": "XMLHttpRequest"}
WINES = "/api/v1/wines"


def text(resp):
    return re.sub(r"\s+", " ", html.unescape(resp.get_data(as_text=True)))


def add_wine(session, country, producer="Ridge"):
    wine = Wine(producer=producer, wine_type="red", country=country)
    session.add(wine)
    session.commit()
    return wine


# --- the list and what's typed -------------------------------------------------------


TOP_PRODUCERS = {
    "Italy", "France", "Spain", "United States", "Australia", "Argentina",
    "Chile", "South Africa", "Germany", "Portugal", "Russia", "Romania",
}  # fmt: skip


def test_the_list_starts_with_the_biggest_wine_producers(session):
    assert set(session.scalars(select(Country.name))) == TOP_PRODUCERS


@pytest.mark.parametrize(
    ("typed", "name"),
    [
        ("France", "France"),
        ("  FRANCE ", "France"),
        ("USA", "United States"),
        ("u.s.a.", "United States"),
        ("US", "United States"),
        ("rsa", "South Africa"),
    ],
)
def test_typed_country_takes_the_lists_spelling(session, typed, name):
    assert resolve_country(session, typed) == name


def test_added_countries_match_without_accents_and_by_other_names(session):
    session.add_all([Country(name="Côte d'Ivoire"), Country(name="United Kingdom")])
    session.commit()
    assert resolve_country(session, "cote d'ivoire") == "Côte d'Ivoire"
    assert resolve_country(session, "UK") == "United Kingdom"


@pytest.mark.parametrize("typed", ["un", "Untied States", "", "Narnia", "UK", "Saudi Arabia"])
def test_a_country_not_on_the_list_is_refused(session, typed):
    with pytest.raises(ValidationError) as caught:
        resolve_country(session, typed)
    assert caught.value.field == "country"


def test_countries_the_cellar_uses_come_first(session):
    add_wine(session, "United States")
    add_wine(session, "United States", "Kistler")
    add_wine(session, "France")
    names = countries_for_picking(session)
    assert names[:3] == ["United States", "France", "Argentina"]
    assert names.count("United States") == 1


# --- saving a wine ----------------------------------------------------------------------


def test_api_saves_the_lists_spelling_and_refuses_others(api):
    body = {"producer": "Ridge", "wine_type": "red", "country": "usa"}
    resp = api.post(WINES, json=body)
    assert resp.status_code == 201 and resp.get_json()["country"] == "United States"

    resp = api.post(WINES, json={**body, "country": "un"})
    assert resp.status_code == 400
    assert "country" in resp.get_json()["error"]["details"]["fields"]


def test_form_refuses_a_country_not_on_the_list(auth_client, session):
    form = {"producer": "Ridge", "wine_type": "red", "country": "un", "quantity": "1"}
    resp = auth_client.post("/wines/new", data=form, headers=HTMX)
    assert resp.status_code == 422
    assert "Pick one from the list, or add it under Settings → Countries." in text(resp)
    assert session.scalars(select(Wine)).all() == []


def test_form_country_is_pick_only_with_other_names(auth_client, session):
    body = text(auth_client.get("/wines/new"))
    assert 'data-combo-strict="/countries"' in body
    assert (
        '<option value="United States" data-aliases="usa|us|united states of america|america">'
        in body
    )


# --- Settings → Countries ---------------------------------------------------------------


def test_add_a_country_then_use_it(auth_client, api):
    resp = auth_client.post("/countries", data={"name": "England"}, headers=HTMX)
    assert resp.status_code == 200 and "Added England." in text(resp)
    body = {"producer": "Nyetimber", "wine_type": "sparkling", "country": "england"}
    assert api.post(WINES, json=body).get_json()["country"] == "England"


def test_renaming_a_country_renames_it_on_wines(auth_client, session):
    session.add(Country(name="Turkey"))
    wine = add_wine(session, "Turkey")
    turkey = session.scalar(select(Country).where(Country.name == "Turkey"))
    page = text(auth_client.get("/countries"))
    assert re.search(r"Turkey</span> <span[^>]*>1 wine</span>", page)

    resp = auth_client.patch(f"/countries/{turkey.id}", data={"name": "Türkiye"}, headers=HTMX)
    assert resp.status_code == 200
    session.expire_all()
    assert session.get(Wine, wine.id).country == "Türkiye"


def test_a_country_in_use_cant_be_deleted(auth_client, session):
    add_wine(session, "Chile")
    chile, romania = (
        session.scalar(select(Country.id).where(Country.name == name))
        for name in ("Chile", "Romania")
    )
    assert auth_client.delete(f"/countries/{chile}", headers=HTMX).status_code == 409
    assert auth_client.delete(f"/countries/{romania}", headers=HTMX).status_code == 200


def test_settings_links_to_countries(auth_client, session):
    assert 'href="/countries"' in text(auth_client.get("/settings"))


# --- migration 0013 ------------------------------------------------------------------


def test_0013_brings_existing_countries_into_line(app):
    cfg = alembic_config(app)
    command.upgrade(cfg, "0012")
    path = db_path(app.config["DATA_DIR"])
    conn = sqlite3.connect(path)
    conn.executemany(
        "INSERT INTO wines (producer, wine_type, volume_ml, country) VALUES ('x', 'red', 750, ?)",
        [("USA",), ("U.S.",), ("france",), ("France",), ("Narnia",), ("narnia",)],
    )
    conn.commit()
    conn.close()

    command.upgrade(cfg, "head")
    conn = sqlite3.connect(path)
    countries = [r[0] for r in conn.execute("SELECT country FROM wines ORDER BY id")]
    names = {r[0] for r in conn.execute("SELECT name FROM countries")}
    conn.close()
    assert countries == ["United States"] * 2 + ["France"] * 2 + ["Narnia"] * 2
    assert "Narnia" in names and "narnia" not in names and "USA" not in names


def test_0014_keeps_the_top_producers_and_countries_in_use(app):
    cfg = alembic_config(app)
    command.upgrade(cfg, "0012")
    path = db_path(app.config["DATA_DIR"])
    conn = sqlite3.connect(path)
    conn.executemany(
        "INSERT INTO wines (producer, wine_type, volume_ml, country) VALUES ('x', 'red', 750, ?)",
        [("USA",), ("Georgia",), ("Narnia",)],
    )
    conn.commit()
    conn.close()

    command.upgrade(cfg, "0013")
    assert ("Saudi Arabia",) in _rows(path, "SELECT name FROM countries")
    command.upgrade(cfg, "head")
    names = {name for (name,) in _rows(path, "SELECT name FROM countries")}
    assert names == TOP_PRODUCERS | {"Georgia", "Narnia"}


def _rows(path, sql):
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()
