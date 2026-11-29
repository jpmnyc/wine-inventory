import sqlite3

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import text

from wine.db import Base, db_path, get_engine, get_session
from wine.migrate import alembic_config


def test_sqlite_pragmas_are_set_on_every_connection(app):
    engine = get_engine(app)
    for _ in range(2):  # a fresh connection each time, not just the first
        with engine.connect() as conn:
            assert conn.execute(text("PRAGMA journal_mode")).scalar() == "wal"
            assert conn.execute(text("PRAGMA synchronous")).scalar() == 1  # NORMAL
            assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
            assert conn.execute(text("PRAGMA busy_timeout")).scalar() == 15000
        engine.dispose()


def test_db_file_lives_in_data_dir(app, tmp_path):
    with get_engine(app).connect():
        pass
    assert db_path(tmp_path).exists()


def test_flask_db_upgrade_creates_db_at_head(app, tmp_path):
    result = app.test_cli_runner().invoke(args=["db", "upgrade"])
    assert result.exit_code == 0, result.output

    conn = sqlite3.connect(db_path(tmp_path))
    try:
        (version,) = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        tables = {
            name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
    finally:
        conn.close()
    assert version == ScriptDirectory.from_config(alembic_config(app)).get_current_head()
    assert tables == {"alembic_version"} | set(Base.metadata.tables)


def test_migrations_match_models(migrated_app):
    """Fails if a model changed without a matching `flask db revision`."""
    with get_engine(migrated_app).connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []


def test_upgrade_is_idempotent(app):
    runner = app.test_cli_runner()
    assert runner.invoke(args=["db", "upgrade"]).exit_code == 0
    assert runner.invoke(args=["db", "upgrade"]).exit_code == 0


def test_one_session_per_request_closed_on_teardown(app):
    with app.app_context():
        session = get_session()
        assert get_session() is session
        session.execute(text("SELECT 1"))
    with app.app_context():
        assert get_session() is not session


def test_0007_keeps_tastings_and_constraints(app):
    """0007 rebuilds tasting_events (SQLite batch mode): rows and constraints must survive."""
    cfg = alembic_config(app)
    command.upgrade(cfg, "0006")
    conn = sqlite3.connect(db_path(app.config["DATA_DIR"]))
    conn.executescript(
        """
        INSERT INTO wines (id, producer, wine_type, volume_ml, country)
            VALUES (1, 'Ridge', 'red', 750, 'USA');
        INSERT INTO bottle_lots (id, wine_id, quantity) VALUES (1, 1, 2);
        INSERT INTO tasting_events (wine_id, bottle_lot_id, date, rating_half_stars)
            VALUES (1, 1, '2025-01-02', 8);
        """
    )
    conn.commit()
    conn.close()

    command.upgrade(cfg, "head")
    conn = sqlite3.connect(db_path(app.config["DATA_DIR"]))
    try:
        assert conn.execute(
            "SELECT wine_id, bottle_lot_id, date, rating_half_stars FROM tasting_events"
        ).fetchall() == [(1, 1, "2025-01-02", 8)]
        ddl = conn.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'tasting_events'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert "ck_tasting_events_rating_range" in ddl
    assert "fk_tasting_events_bottle_lot_same_wine" in ddl
    assert "date DATE," in ddl  # nullable now

    command.downgrade(cfg, "0006")  # undated rows would get today's date; none here


def test_0009_up_and_down_with_tastings_present(app):
    """0009 adds lot columns without rebuilding bottle_lots (tastings point at it)."""
    cfg = alembic_config(app)
    command.upgrade(cfg, "0008")
    path = db_path(app.config["DATA_DIR"])
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        INSERT INTO wines (id, producer, wine_type, volume_ml, country)
            VALUES (1, 'Ridge', 'red', 750, 'USA');
        INSERT INTO bottle_lots (id, wine_id, quantity) VALUES (1, 1, 2);
        INSERT INTO tasting_events (wine_id, bottle_lot_id, date) VALUES (1, 1, '2025-01-02');
        """
    )
    conn.commit()
    conn.close()

    command.upgrade(cfg, "head")
    conn = sqlite3.connect(path)
    try:
        assert conn.execute("SELECT unaccounted_qty FROM bottle_lots").fetchall() == [(0,)]
    finally:
        conn.close()

    command.downgrade(cfg, "0008")
    conn = sqlite3.connect(path)
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(bottle_lots)")}
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        tastings = conn.execute("SELECT bottle_lot_id FROM tasting_events").fetchall()
    finally:
        conn.close()
    assert "unaccounted_qty" not in columns and "unaccounted_since" not in columns
    assert not tables & {"counts", "count_changes", "count_racks"}
    assert not any(t.startswith("_alembic_tmp") for t in tables)
    assert tastings == [(1,)]


def _rows(path, sql):
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def test_0010_rebuilds_wines_keeping_everything_that_points_at_it(app):
    """wines is a parent table: the rebuild runs with foreign keys off, and
    they must be back on for the app afterwards."""
    cfg = alembic_config(app)
    command.upgrade(cfg, "0009")
    path = db_path(app.config["DATA_DIR"])
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        INSERT INTO wines (id, producer, wine_type, volume_ml, country)
            VALUES (1, 'Ridge', 'red', 750, 'USA');
        INSERT INTO varietals (id, name) VALUES (1, 'Zinfandel');
        INSERT INTO wine_varietals (wine_id, varietal_id, position) VALUES (1, 1, 0);
        INSERT INTO bottle_lots (id, wine_id, quantity) VALUES (1, 1, 2);
        INSERT INTO tasting_events (wine_id, bottle_lot_id, date) VALUES (1, 1, '2025-01-02');
        """
    )
    conn.commit()
    conn.close()

    command.upgrade(cfg, "head")
    ddl = _rows(path, "SELECT sql FROM sqlite_master WHERE name = 'wines'")[0][0]
    assert "country VARCHAR(200) NOT NULL" in ddl
    assert _rows(path, "SELECT count(*) FROM wine_varietals") == [(1,)]
    assert _rows(path, "SELECT count(*) FROM bottle_lots") == [(1,)]
    assert _rows(path, "SELECT count(*) FROM tasting_events") == [(1,)]
    assert _rows(path, "PRAGMA foreign_key_check") == []
    with app.app_context():  # the pooled connection the migration used
        assert get_session().execute(text("PRAGMA foreign_keys")).scalar() == 1

    command.downgrade(cfg, "0009")
    ddl = _rows(path, "SELECT sql FROM sqlite_master WHERE name = 'wines'")[0][0]
    assert "country VARCHAR(200)," in ddl
    assert _rows(path, "SELECT count(*) FROM tasting_events") == [(1,)]
    tables = {r[0] for r in _rows(path, "SELECT name FROM sqlite_master WHERE type='table'")}
    assert not any(t.startswith("_alembic_tmp") for t in tables)
    with app.app_context():
        assert get_session().execute(text("PRAGMA foreign_keys")).scalar() == 1


def test_0010_refuses_wines_without_a_country(app):
    cfg = alembic_config(app)
    command.upgrade(cfg, "0009")
    path = db_path(app.config["DATA_DIR"])
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO wines (producer, wine_type, volume_ml) VALUES ('Ridge', 'red', 750)")
    conn.commit()
    conn.close()
    with pytest.raises(RuntimeError, match=r"1 wine\(s\) have no country \(#1 Ridge\)"):
        command.upgrade(cfg, "head")
    assert _rows(path, "SELECT version_num FROM alembic_version") == [("0009",)]


def test_0011_up_and_down_keeps_wines(app):
    """0011 only adds `not_duplicates`; going back drops it and nothing else."""
    cfg = alembic_config(app)
    command.upgrade(cfg, "0010")
    path = db_path(app.config["DATA_DIR"])
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        INSERT INTO wines (id, producer, wine_type, volume_ml, country)
            VALUES (1, 'Ridge', 'red', 750, 'USA'), (2, 'Ridge', 'red', 750, 'USA');
        """
    )
    conn.commit()
    conn.close()

    command.upgrade(cfg, "head")
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("INSERT INTO not_duplicates VALUES (1, 2)")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO not_duplicates VALUES (2, 1)")  # smaller id first
    conn.execute("DELETE FROM wines WHERE id = 2")
    assert conn.execute("SELECT count(*) FROM not_duplicates").fetchone() == (0,)
    conn.commit()
    conn.close()

    command.downgrade(cfg, "0010")
    tables = {r[0] for r in _rows(path, "SELECT name FROM sqlite_master WHERE type='table'")}
    assert "not_duplicates" not in tables
    assert _rows(path, "SELECT id FROM wines") == [(1,)]


def test_0012_adds_the_follow_up_flag_keeping_wines(app):
    """0012 is a plain ADD COLUMN: wines and everything pointing at them stay."""
    cfg = alembic_config(app)
    command.upgrade(cfg, "0011")
    path = db_path(app.config["DATA_DIR"])
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        INSERT INTO wines (id, producer, wine_type, volume_ml, country)
            VALUES (1, 'Ridge', 'red', 750, 'USA');
        INSERT INTO bottle_lots (id, wine_id, quantity) VALUES (1, 1, 2);
        """
    )
    conn.commit()
    conn.close()

    command.upgrade(cfg, "0012")
    conn = sqlite3.connect(path)
    try:
        assert conn.execute("SELECT id, producer, follow_up_at FROM wines").fetchall() == [
            (1, "Ridge", None)
        ]
        assert conn.execute("SELECT wine_id, quantity FROM bottle_lots").fetchall() == [(1, 2)]
    finally:
        conn.close()

    command.downgrade(cfg, "0011")
    conn = sqlite3.connect(path)
    try:
        assert conn.execute("SELECT id, producer FROM wines").fetchall() == [(1, "Ridge")]
    finally:
        conn.close()
