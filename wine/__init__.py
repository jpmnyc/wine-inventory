import secrets
from typing import Any

from flask import Flask

from wine.config import load_config
from wine.errors import register_error_handlers


def create_app(config_overrides: dict[str, Any] | None = None) -> Flask:
    app = Flask(__name__)
    app.config.update(load_config())
    if config_overrides:
        app.config.update(config_overrides)

    if not app.config["SECRET_KEY"]:
        if not (app.config.get("TESTING") or app.debug):
            raise RuntimeError("SECRET_KEY must be set (see .env.example).")
        # Throwaway key for dev/tests: sessions won't survive a restart.
        app.config["SECRET_KEY"] = secrets.token_hex(32)

    app.json.sort_keys = app.config["JSON_SORT_KEYS"]
    app.json.ensure_ascii = False  # send "Grüner", not "Gr\u00fcner"
    register_error_handlers(app)

    from wine import auth, db, pages, security
    from wine.cli import register_cli
    from wine.migrate import db_cli

    db.init_app(app)
    security.init_app(app)  # CSRF check runs before the login check
    auth.init_app(app)
    app.cli.add_command(db_cli)
    register_cli(app)

    from wine.api import api_v1

    app.register_blueprint(api_v1)
    pages.init_app(app)
    return app
