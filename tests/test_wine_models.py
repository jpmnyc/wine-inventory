from datetime import date

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from wine.models import Varietal, Wine, WineType, WineVarietal
from wine.services.wines import build_wine
from wine.validation import ValidationError


@pytest.fixture
def grapes(session):
    cab, merlot, cf = (
        Varietal(name="Cabernet Sauvignon"),
        Varietal(name="Merlot"),
        Varietal(name="Cabernet Franc"),
    )
    session.add_all([cab, merlot, cf])
    session.commit()
    return cab, merlot, cf


def make_wine(**overrides) -> Wine:
    fields = {"producer": "Château Test", "wine_type": "red", "vintage": 2018, "country": "France"}
    fields.update(overrides)
    return Wine(**fields)


def test_create_wine_with_two_grape_blend(session, grapes):
    cab, merlot, _ = grapes
    wine = make_wine(wine_name="Grand Vin", region="Pauillac", country="France", abv=13.5)
    wine.varietals = [
        WineVarietal(varietal=cab, percentage=70, position=0),
        WineVarietal(varietal=merlot, percentage=30, position=1),
    ]
    session.add(wine)
    session.commit()
    session.expire_all()

    loaded = session.get(Wine, wine.id)
    assert [(wv.varietal.name, wv.percentage) for wv in loaded.varietals] == [
        ("Cabernet Sauvignon", 70.0),
        ("Merlot", 30.0),
    ]
    assert loaded.wine_type is WineType.RED
    assert loaded.volume_ml == 750
    assert loaded.created_at is not None and loaded.updated_at is not None


def test_blend_without_percentages_and_non_vintage(session, grapes):
    cab, merlot, _ = grapes
    wine = make_wine(vintage=None, wine_type=WineType.SPARKLING)
    wine.varietals = [WineVarietal(varietal=cab), WineVarietal(varietal=merlot)]
    session.add(wine)
    session.commit()
    assert wine.vintage is None
    assert all(wv.percentage is None for wv in wine.varietals)


def test_text_fields_normalized(session):
    wine = make_wine(producer="  Ridge   Vineyards ", wine_name="   ", region=" Santa Cruz ")
    session.add(wine)
    session.commit()
    assert (wine.producer, wine.wine_name, wine.region) == ("Ridge Vineyards", None, "Santa Cruz")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("producer", "   "),
        ("producer", None),
        ("wine_type", "orange"),
        ("vintage", 1799),
        ("vintage", date.today().year + 2),
        ("vintage", "2018"),
        ("abv", -1),
        ("abv", 100.5),
        ("volume_ml", 0),
        ("drink_from_year", 1700),
        ("drink_to_year", 2500),
        ("barcode", "12-34"),
    ],
)
def test_invalid_field_values_rejected(field, value):
    with pytest.raises(ValidationError) as exc:
        make_wine(**{field: value})
    assert exc.value.field == field


def test_next_year_vintage_allowed():
    assert make_wine(vintage=date.today().year + 1).vintage == date.today().year + 1


def test_drink_window_order_checked_on_flush(session):
    session.add(make_wine(drink_from_year=2030, drink_to_year=2025))
    with pytest.raises(ValidationError, match="drink_from_year"):
        session.flush()


def test_drink_window_order_checked_on_update(session):
    wine = make_wine(drink_from_year=2025, drink_to_year=2030)
    session.add(wine)
    session.commit()
    wine.drink_to_year = 2020
    with pytest.raises(ValidationError, match="drink_from_year"):
        session.commit()


def test_blend_percentages_over_100_rejected(session, grapes):
    cab, merlot, _ = grapes
    wine = make_wine()
    wine.varietals = [
        WineVarietal(varietal=cab, percentage=80),
        WineVarietal(varietal=merlot, percentage=30),
    ]
    session.add(wine)
    with pytest.raises(ValidationError, match="add up to 100"):
        session.flush()


def test_adding_grape_to_existing_wine_revalidates_blend(session, grapes):
    cab, merlot, _ = grapes
    wine = make_wine()
    wine.varietals = [WineVarietal(varietal=cab, percentage=90)]
    session.add(wine)
    session.commit()
    session.add(WineVarietal(wine=wine, varietal=merlot, percentage=20))
    with pytest.raises(ValidationError, match="add up to 100"):
        session.flush()


def test_same_varietal_twice_rejected(session, grapes):
    cab, _, _ = grapes
    wine = make_wine()
    wine.varietals = [WineVarietal(varietal=cab), WineVarietal(varietal=cab)]
    session.add(wine)
    with pytest.raises(ValidationError, match="twice"):
        session.flush()


@pytest.mark.parametrize("pct", [0, -5, 101])
def test_percentage_range(pct):
    with pytest.raises(ValidationError):
        WineVarietal(percentage=pct)


def test_deleting_wine_deletes_its_blend_rows(session, grapes):
    cab, merlot, _ = grapes
    wine = make_wine()
    wine.varietals = [WineVarietal(varietal=cab), WineVarietal(varietal=merlot)]
    session.add(wine)
    session.commit()
    session.delete(wine)
    session.commit()
    assert session.scalars(select(WineVarietal)).all() == []
    assert len(session.scalars(select(Varietal)).all()) == 3  # grapes themselves untouched


def test_varietal_in_use_cannot_be_deleted(session, grapes):
    cab, _, _ = grapes
    wine = make_wine()
    wine.varietals = [WineVarietal(varietal=cab)]
    session.add(wine)
    session.commit()
    session.delete(cab)
    with pytest.raises(IntegrityError):
        session.commit()


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO wines (producer, wine_type) VALUES ('X', 'red')",  # no country (0010)
        "INSERT INTO wines (country, producer, wine_type) VALUES ('US', '  ', 'red')",
        "INSERT INTO wines (country, producer, wine_type) VALUES ('US', 'X', 'orange')",
        "INSERT INTO wines (country, producer, wine_type, vintage) VALUES ('US', 'X', 'red', 1700)",
        "INSERT INTO wines (country, producer, wine_type, abv) VALUES ('US', 'X', 'red', 120)",
        "INSERT INTO wines (country, producer, wine_type, volume_ml) VALUES ('US', 'X', 'red', 0)",
        "INSERT INTO wines (country, producer, wine_type, drink_from_year, drink_to_year)"
        " VALUES ('US', 'X', 'red', 2030, 2020)",
    ],
)
def test_database_constraints_hold_without_orm(session, sql):
    with pytest.raises(IntegrityError):
        session.execute(text(sql))
        session.commit()


def test_database_defaults_without_orm(session):
    session.execute(
        text("INSERT INTO wines (country, producer, wine_type) VALUES ('France', 'X', 'white')")
    )
    session.commit()
    row = session.execute(text("SELECT volume_ml, created_at FROM wines")).one()
    assert row.volume_ml == 750
    assert row.created_at is not None


@pytest.mark.parametrize("country", [None, "", "   "])
def test_country_is_required(country):
    with pytest.raises(ValidationError) as exc:
        make_wine(country=country)
    assert exc.value.field == "country"


def test_build_wine_without_a_country_is_a_validation_error(session):
    with pytest.raises(ValidationError) as exc:
        build_wine(session, {"producer": "X", "wine_type": "red"})
    assert exc.value.field == "country"
