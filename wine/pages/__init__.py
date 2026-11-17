"""Server-rendered pages (DESIGN.md "User Interface"): Jinja + htmx fragments.

Writes go through the same services as the JSON API; the API is used from
JavaScript only by the camera, upload, barcode and OCR flows.
"""

from functools import cache
from pathlib import Path

from flask import Blueprint, Flask, redirect, request, url_for
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from wine.auth import is_authenticated, log_in, log_out, public, safe_next
from wine.db import get_session
from wine.errors import APIError
from wine.models import Capture
from wine.pages.common import render
from wine.security import login_rate_limit

bp = Blueprint("pages", __name__)

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


# --- signing in -------------------------------------------------------------------


@bp.get("/login")
@public
def login():
    next_path = safe_next(request.args.get("next"))
    if is_authenticated():
        return redirect(next_path)
    return render("login.html", "_login_form.html", next=next_path, errors={})


@bp.post("/login")
@public
@login_rate_limit
def login_submit():
    next_path = safe_next(request.form.get("next"))
    password = request.form.get("password", "")
    if not password:
        return render(
            "login.html",
            "_login_form.html",
            422,
            next=next_path,
            errors={"password": "Enter the password."},
        )
    try:
        log_in(password)
    except APIError as exc:
        # 401 counts toward the login rate limit; 503 = no password configured.
        return render(
            "login.html",
            "_login_form.html",
            exc.status,
            next=next_path,
            errors={"password": exc.message},
        )
    if request.headers.get("HX-Request"):
        return "", 204, {"HX-Redirect": next_path}
    return redirect(next_path)


@bp.post("/logout")
@public
def logout():
    log_out()
    if request.headers.get("HX-Request"):
        return "", 204, {"HX-Redirect": url_for("pages.login")}
    return redirect(url_for("pages.login"))


# --- placeholders until each page's task (10.2 – 10.9) ---------------------------------


def _placeholder(active: str, title: str, task: str):
    return render("placeholder.html", active=active, title=title, task=task)


@bp.get("/")
def cellar():
    return _placeholder("cellar", "Cellar", "10.2")


@bp.get("/drink-soon")
def drink_soon():
    return _placeholder("drink-soon", "Drink soon", "10.2")


@bp.get("/inbox")
def inbox():
    return _placeholder("inbox", "Inbox", "10.5")


@bp.get("/locations")
def locations():
    return _placeholder("locations", "Locations", "10.6")


@bp.get("/wines/new")
def add_wine():
    return _placeholder("add", "Add wine", "10.4")


@bp.get("/capture")
def capture():
    return _placeholder("capture", "Capture", "10.8")


@bp.get("/settings")
def settings():
    return _placeholder("settings", "Settings", "10.9")


@bp.get("/more")
def more():
    """The phone's "More" tab: the links that don't fit in the bottom bar."""
    return render("more.html", active="more", title="More")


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


def init_app(app: Flask) -> None:
    app.register_blueprint(bp)
    app.add_template_global(static_url)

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
