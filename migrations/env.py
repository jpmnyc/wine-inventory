"""Alembic environment. Invoked via `flask db ...` (see wine/migrate.py)."""

from alembic import context

import wine.models  # noqa: F401  (registers all models on Base.metadata)
from wine.db import Base

config = context.config
target_metadata = Base.metadata


def run_migrations_online() -> None:
    engine = config.attributes["engine"]
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,  # SQLite can't ALTER most things; batch mode rebuilds tables
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()
        # A migration may turn foreign keys off to rebuild a parent table (0010).
        # The pragma is ignored inside a transaction, so it can only go back on
        # here, after the commit; this connection returns to the app's pool.
        connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        if connection.exec_driver_sql("PRAGMA foreign_keys").scalar() != 1:
            raise RuntimeError("foreign keys are still off after migrating")


if context.is_offline_mode():
    raise RuntimeError("Offline (SQL script) migrations are not supported.")
run_migrations_online()
