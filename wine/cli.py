"""App-level `flask ...` commands (migrations live in wine/migrate.py)."""

import click
from flask import Flask

from wine.db import get_session
from wine.services.varietals import count_varietals, seed_varietals


def register_cli(app: Flask) -> None:
    @app.cli.command("seed-varietals")
    def seed_varietals_cmd() -> None:
        """Add the starter grape list. Safe to run repeatedly."""
        session = get_session()
        added = seed_varietals(session)
        click.echo(f"Added {len(added)} varietals ({count_varietals(session)} total).")
