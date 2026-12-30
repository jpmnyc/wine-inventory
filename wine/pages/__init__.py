"""Server-rendered pages (DESIGN.md "User Interface"): Jinja + htmx fragments.

Writes go through the same services as the JSON API; the API is used from
JavaScript only by the camera, upload, barcode and OCR flows.
"""

from functools import cache
from pathlib import Path

from flask import Blueprint, Flask, send_from_directory, url_for
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from wine.auth import is_authenticated, public
from wine.db import get_session
from wine.models import Capture

bp = Blueprint("pages", __name__)

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

# The views register themselves on `bp`.
from wine.pages import (  # noqa: E402, F401
    account,
    capture,
    cellar,
    display,
    duplicates,
    inbox,
    locations,
    more,
    phone,
    reference,
    settings,
    stats,
    wine,
    wine_form,
)

# --- shared template context -----------------------------------------------------------


@cache
def _static_version(filename: str) -> int:
    """Cache-busting: the file's mtime, read once per process (a deploy restarts it)."""
    try:
        return int((STATIC_DIR / filename).stat().st_mtime)
    except OSError:
        return 0


def static_url(filename: str) -> str:
    return url_for("static", filename=filename, v=_static_version(filename))


@bp.get("/favicon.ico")
@public
def favicon():
    """Browsers and link previewers ask for /favicon.ico whatever the page links."""
    return send_from_directory(STATIC_DIR, "favicon.ico", max_age=7 * 24 * 3600)


def init_app(app: Flask) -> None:
    app.register_blueprint(bp)
    app.add_template_global(static_url)
    display.init_app(app)

    @app.context_processor
    def _shell_context():
        authenticated = is_authenticated()
        inbox_count = None
        if authenticated:
            try:
                inbox_count = get_session().scalar(select(func.count()).select_from(Capture))
            except SQLAlchemyError:
                inbox_count = None  # still render the page (e.g. the 500 page itself)
        return {"authenticated": authenticated, "inbox_count": inbox_count}
