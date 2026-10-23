"""`flask db ...` commands: a thin wrapper around Alembic.

Migrations live in `migrations/`; there is no alembic.ini — configuration is
built here so the database path always comes from the app config.
"""

from pathlib import Path

import click
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from flask import Flask, current_app
from flask.cli import AppGroup

from wine.db import get_engine

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"

db_cli = AppGroup("db", help="Database migrations (Alembic).")


def alembic_config(app: Flask) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.attributes["engine"] = get_engine(app)
    return cfg


def upgrade(app: Flask, revision: str = "head") -> None:
    command.upgrade(alembic_config(app), revision)


def _next_rev_id(cfg: Config) -> str:
    """Sequential ids (0001, 0002, ...) so migration files sort in order."""
    script = ScriptDirectory.from_config(cfg)
    numbers = [int(r.revision) for r in script.walk_revisions() if r.revision.isdigit()]
    return f"{max(numbers, default=0) + 1:04d}"


@db_cli.command("upgrade")
@click.argument("revision", default="head")
def upgrade_cmd(revision: str) -> None:
    """Upgrade the database to REVISION (default: head)."""
    upgrade(current_app, revision)
    click.echo(f"Database upgraded to {revision}.")


@db_cli.command("downgrade")
@click.argument("revision", default="-1")
def downgrade_cmd(revision: str) -> None:
    """Downgrade the database to REVISION (default: one step back)."""
    command.downgrade(alembic_config(current_app), revision)


@db_cli.command("revision")
@click.option("-m", "--message", required=True, help="Short description of the change.")
@click.option("--autogenerate/--empty", default=True, help="Diff models against the DB.")
def revision_cmd(message: str, autogenerate: bool) -> None:
    """Create a new migration file."""
    cfg = alembic_config(current_app)
    command.revision(cfg, message=message, autogenerate=autogenerate, rev_id=_next_rev_id(cfg))


@db_cli.command("current")
def current_cmd() -> None:
    """Show the database's current revision."""
    command.current(alembic_config(current_app))


@db_cli.command("history")
def history_cmd() -> None:
    """List migrations."""
    command.history(alembic_config(current_app))
