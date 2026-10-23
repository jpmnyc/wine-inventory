"""App-level `flask ...` commands (migrations live in wine/migrate.py)."""

import click
from flask import Flask

from wine.auth import MIN_PASSWORD_LEN, hash_password
from wine.db import get_session
from wine.services.varietals import count_varietals, seed_varietals


def register_cli(app: Flask) -> None:
    @app.cli.command("seed-varietals")
    def seed_varietals_cmd() -> None:
        """Add the starter grape list. Safe to run repeatedly."""
        session = get_session()
        added = seed_varietals(session)
        click.echo(f"Added {len(added)} varietals ({count_varietals(session)} total).")

    @app.cli.command("set-password")
    def set_password_cmd() -> None:
        """Hash a new app password and print the .env line to use."""
        password = click.prompt(
            "New password", hide_input=True, confirmation_prompt="Repeat password"
        )
        if len(password) < MIN_PASSWORD_LEN:
            raise click.ClickException(f"Password must be at least {MIN_PASSWORD_LEN} characters.")
        click.echo("\nAdd this line to your .env (replacing any existing one), then restart:\n")
        # Single quotes stop .env/compose from expanding the `$` in the hash.
        click.echo(f"APP_PASSWORD_HASH='{hash_password(password)}'")
        click.echo("\nChanging the password logs out every existing session.")
