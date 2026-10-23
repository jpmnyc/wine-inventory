import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from wine.models import StorageUnit, Varietal
from wine.models.reference import NAME_MAX_LEN
from wine.services.varietals import SEED_VARIETALS, count_varietals, seed_varietals

MODELS = [Varietal, StorageUnit]


@pytest.mark.parametrize("model", MODELS)
def test_name_unique_ignoring_case(session, model):
    session.add(model(name="SubZero"))
    session.commit()
    session.add(model(name="subzero"))
    with pytest.raises(IntegrityError):
        session.commit()


@pytest.mark.parametrize("model", MODELS)
def test_name_whitespace_normalized(session, model):
    obj = model(name="  Wine   Enthusiast  Left ")
    session.add(obj)
    session.commit()
    assert obj.name == "Wine Enthusiast Left"


@pytest.mark.parametrize("model", MODELS)
@pytest.mark.parametrize("bad", ["", "   ", "x" * (NAME_MAX_LEN + 1)])
def test_invalid_names_rejected_by_model(model, bad):
    with pytest.raises(ValueError):
        model(name=bad)


@pytest.mark.parametrize("table", ["varietals", "storage_units"])
def test_blank_name_rejected_by_database(session, table):
    # Bypass the ORM validator to prove the CHECK constraint holds on its own.
    with pytest.raises(IntegrityError):
        session.execute(text(f"INSERT INTO {table} (name) VALUES ('  ')"))
        session.commit()


def test_seed_is_idempotent(session):
    first = seed_varietals(session)
    assert len(first) == len(SEED_VARIETALS)
    assert seed_varietals(session) == []
    assert count_varietals(session) == len(SEED_VARIETALS)


def test_seed_skips_names_user_already_added_in_other_case(session):
    session.add(Varietal(name="merlot"))
    session.commit()
    added = seed_varietals(session)
    assert "Merlot" not in added
    assert count_varietals(session) == len(SEED_VARIETALS)
    assert session.scalar(select(Varietal.name).where(Varietal.name == "MERLOT")) == "merlot"


def test_seed_list_has_no_duplicates():
    folded = [name.casefold() for name in SEED_VARIETALS]
    assert len(folded) == len(set(folded))


def test_seed_varietals_cli(migrated_app):
    runner = migrated_app.test_cli_runner()
    first = runner.invoke(args=["seed-varietals"])
    assert first.exit_code == 0, first.output
    assert f"Added {len(SEED_VARIETALS)} varietals" in first.output
    second = runner.invoke(args=["seed-varietals"])
    assert "Added 0 varietals" in second.output
