import warnings
from datetime import date

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, SAWarning

from wine.models import BottleLot, StorageUnit, TastingEvent, Wine
from wine.validation import ValidationError


@pytest.fixture
def cellar(session):
    fridge = StorageUnit(name="SubZero")
    a = Wine(
        country="France", producer="Ridge", wine_name="Monte Bello", wine_type="red", vintage=2016
    )
    b = Wine(
        country="France",
        producer="Dauvissat",
        wine_name="Les Clos",
        wine_type="white",
        vintage=2019,
    )
    lot_a = BottleLot(
        wine=a,
        quantity=6,
        purchase_price_cents=24_999,
        purchase_date=date(2024, 3, 1),
        storage_unit=fridge,
        rack_number="3",
    )
    lot_b = BottleLot(wine=b, quantity=2)
    session.add_all([fridge, a, b, lot_a, lot_b])
    session.commit()
    return {"fridge": fridge, "a": a, "b": b, "lot_a": lot_a, "lot_b": lot_b}


def test_lot_fields_and_defaults(session, cellar):
    session.expire_all()
    lot = session.get(BottleLot, cellar["lot_a"].id)
    assert lot.quantity == 6
    assert lot.purchase_price_cents == 24_999
    assert lot.storage_unit.name == "SubZero"
    assert lot.added_at is not None
    assert [x.id for x in lot.wine.lots] == [lot.id]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("quantity", -1),
        ("quantity", None),
        ("quantity", 2.5),
        ("purchase_price_cents", -100),
        ("purchase_price_cents", 19.99),  # dollars by mistake: must be integer cents
        ("purchase_date", "2024-03-01"),
    ],
)
def test_invalid_lot_values_rejected(field, value):
    with pytest.raises(ValidationError) as exc:
        BottleLot(**{field: value})
    assert exc.value.field == field


def test_zero_quantity_lot_allowed_for_history(session, cellar):
    cellar["lot_b"].quantity = 0
    session.commit()


def test_tasting_with_rating_and_lot(session, cellar):
    t = TastingEvent(wine=cellar["a"], bottle_lot=cellar["lot_a"], rating=4.5, notes=" Lovely \n\n")
    session.add(t)
    session.commit()
    session.expire_all()
    loaded = session.get(TastingEvent, t.id)
    assert loaded.rating == 4.5
    assert loaded.rating_half_stars == 9
    assert loaded.notes == "Lovely"
    assert loaded.date == date.today()
    assert loaded.bottle_lot_id == cellar["lot_a"].id


def test_rating_queryable(session, cellar):
    session.add_all(
        [
            TastingEvent(wine=cellar["a"], rating=3),
            TastingEvent(wine=cellar["a"], rating=5),
            TastingEvent(wine=cellar["a"], rating=None),
        ]
    )
    session.commit()
    top = session.scalars(select(TastingEvent).where(TastingEvent.rating >= 4)).all()
    assert [t.rating for t in top] == [5.0]


def test_tasting_without_lot_or_rating(session, cellar):
    t = TastingEvent(wine=cellar["b"])
    session.add(t)
    session.commit()
    assert t.bottle_lot_id is None and t.rating is None


@pytest.mark.parametrize("bad", [4.3, -0.5, 5.5, "4", True])
def test_rating_must_be_half_steps_0_to_5(bad):
    with pytest.raises(ValidationError, match="rating"):
        TastingEvent(rating=bad)


@pytest.mark.parametrize("good", [0, 0.5, 3, 5.0])
def test_rating_valid_values(good):
    assert TastingEvent(rating=good).rating == float(good)


def test_tasting_lot_must_belong_to_same_wine(session, cellar):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SAWarning)
        session.add(TastingEvent(wine=cellar["a"], bottle_lot=cellar["lot_b"]))
        with pytest.raises(ValidationError, match="different wine"):
            session.flush()


def test_tasting_lot_wine_mismatch_rejected_by_database(session, cellar):
    a, lot_b = cellar["a"], cellar["lot_b"]
    with pytest.raises(IntegrityError):
        session.execute(
            text("INSERT INTO tasting_events (wine_id, bottle_lot_id, date) VALUES (:w, :l, :d)"),
            {"w": a.id, "l": lot_b.id, "d": date.today().isoformat()},
        )
        session.commit()


def test_wine_with_lots_cannot_be_deleted(session, cellar):
    session.delete(cellar["b"])
    with pytest.raises(IntegrityError):
        session.commit()


def test_wine_with_only_tastings_cannot_be_deleted(session):
    w = Wine(country="France", producer="X", wine_type="red")
    session.add_all([w, TastingEvent(wine=w)])
    session.commit()
    session.delete(w)
    with pytest.raises(IntegrityError):
        session.commit()


def test_lot_with_tastings_cannot_be_deleted(session, cellar):
    session.add(TastingEvent(wine=cellar["a"], bottle_lot=cellar["lot_a"]))
    session.commit()
    session.delete(cellar["lot_a"])
    with pytest.raises(IntegrityError):
        session.commit()


def test_lot_without_tastings_can_be_deleted(session, cellar):
    session.delete(cellar["lot_b"])
    session.commit()
    assert session.get(BottleLot, cellar["lot_b"].id) is None


def test_storage_unit_holding_lots_cannot_be_deleted(session, cellar):
    session.delete(cellar["fridge"])
    with pytest.raises(IntegrityError):
        session.commit()


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE bottle_lots SET quantity = -1",
        "UPDATE bottle_lots SET purchase_price_cents = -1",
    ],
)
def test_lot_constraints_hold_without_orm(session, cellar, sql):
    with pytest.raises(IntegrityError):
        session.execute(text(sql))
        session.commit()


def test_rating_constraint_holds_without_orm(session, cellar):
    with pytest.raises(IntegrityError):
        session.execute(
            text(
                "INSERT INTO tasting_events (wine_id, date, rating_half_stars) VALUES (:w, :d, 11)"
            ),
            {"w": cellar["a"].id, "d": date.today().isoformat()},
        )
        session.commit()


def test_tasting_date_can_be_unknown(session, cellar):
    t = TastingEvent(wine=cellar["a"], date=None)
    session.add(t)
    session.commit()
    session.expire_all()
    assert session.get(TastingEvent, t.id).date is None


def test_wine_tastings_ordered_newest_first_undated_last(session, cellar):
    a = cellar["a"]
    session.add_all(
        [
            TastingEvent(wine=a, date=date(2024, 1, 1)),
            TastingEvent(wine=a, date=date(2025, 6, 1)),
            TastingEvent(wine=a, date=None),
            TastingEvent(wine=a, date=date(2023, 5, 1)),
        ]
    )
    session.commit()
    session.expire_all()
    dates = [t.date for t in session.get(Wine, a.id).tastings]
    assert dates == [date(2025, 6, 1), date(2024, 1, 1), date(2023, 5, 1), None]
