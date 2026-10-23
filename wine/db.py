"""Database engine, sessions, and SQLite connection settings.

Kept free of Flask so services and CLI modules (backup, integrity) can use it
directly; `init_app` wires it into Flask with one session per request.
"""

import unicodedata
from pathlib import Path

from flask import Flask, g
from sqlalchemy import Engine, MetaData, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

# Seconds a connection waits on a locked database (another gunicorn worker or
# the backup job) before raising "database is locked".
BUSY_TIMEOUT_S = 15

# Deterministic constraint names so Alembic can alter/drop them under SQLite's
# batch mode (unnamed constraints can't be referenced).
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)

    def validate(self) -> None:
        """Cross-field/cross-row rules. Override; called before every flush."""


@event.listens_for(Session, "before_flush")
def _validate_before_flush(session: Session, _ctx, _instances) -> None:
    for obj in session.new | session.dirty:
        if isinstance(obj, Base) and obj not in session.deleted:
            obj.validate()


def fold(value: str | None) -> str | None:
    """Accent- and case-insensitive form for searching: "Château" -> "chateau"."""
    if value is None:
        return None
    decomposed = unicodedata.normalize("NFKD", value)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def _set_sqlite_pragmas(dbapi_conn, _record) -> None:
    # SQL-callable fold(); SQLite's own LIKE/lower() only fold ASCII.
    dbapi_conn.create_function("fold", 1, fold, deterministic=True)
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    # NORMAL in WAL mode: a power cut may lose the last commits but never
    # corrupts the file (see DESIGN.md "Backup & Integrity").
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_S * 1000}")
    cursor.close()


def db_path(data_dir: Path) -> Path:
    return Path(data_dir) / "wine.db"


def make_engine(path: Path) -> Engine:
    path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(f"sqlite:///{path}", connect_args={"timeout": BUSY_TIMEOUT_S})
    event.listen(engine, "connect", _set_sqlite_pragmas)
    return engine


def init_app(app: Flask) -> None:
    engine = make_engine(db_path(app.config["DATA_DIR"]))
    app.extensions["db_engine"] = engine
    app.extensions["db_sessionmaker"] = sessionmaker(bind=engine, expire_on_commit=False)

    @app.teardown_appcontext
    def _close_session(exc: BaseException | None) -> None:
        session: Session | None = g.pop("db_session", None)
        if session is not None:
            if exc is not None:
                session.rollback()
            session.close()


def get_engine(app: Flask) -> Engine:
    return app.extensions["db_engine"]


def get_session() -> Session:
    """The current request's session, created on first use."""
    from flask import current_app

    if "db_session" not in g:
        g.db_session = current_app.extensions["db_sessionmaker"]()
    return g.db_session
