import sqlite3

from sqlalchemy import text

from wine.db import db_path, get_engine, get_session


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
    assert version == "0001"
    assert tables == {"alembic_version"}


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
