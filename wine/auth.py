"""Single shared-password auth (DESIGN.md "Access Control").

Every route — API and pages — requires a logged-in session unless its view is
marked `@public` (static files are public too). Protection is the default, so
new endpoints can't be left open by forgetting a decorator. Signed-out API
calls get a JSON 401; signed-out page visits are sent to the login page.
"""

import hashlib
import hmac
from collections.abc import Callable
from urllib.parse import urlencode, urlsplit

from flask import Flask, current_app, redirect, request, session
from werkzeug.security import check_password_hash, generate_password_hash

from wine.errors import APIError

MIN_PASSWORD_LEN = 8
_SESSION_KEY = "auth"


def public[F: Callable](view: F) -> F:
    """Mark a view as reachable without logging in."""
    view._public = True  # type: ignore[attr-defined]
    return view


def hash_password(password: str) -> str:
    return generate_password_hash(password, method="scrypt")


def _password_fingerprint() -> str:
    """Ties a session to the current password: changing the hash logs everyone out."""
    pw_hash = current_app.config["APP_PASSWORD_HASH"] or ""
    key = current_app.config["SECRET_KEY"].encode()
    return hmac.new(key, pw_hash.encode(), hashlib.sha256).hexdigest()[:32]


def is_authenticated() -> bool:
    stored = session.get(_SESSION_KEY)
    return bool(
        current_app.config["APP_PASSWORD_HASH"]
        and isinstance(stored, str)
        and hmac.compare_digest(stored, _password_fingerprint())
    )


def log_in(password: str) -> None:
    pw_hash = current_app.config["APP_PASSWORD_HASH"]
    if not pw_hash:
        raise APIError(
            503, "auth_not_configured", "No password set. Run `flask set-password` first."
        )
    try:
        matches = check_password_hash(pw_hash, password)
    except ValueError:  # e.g. truncated or still wrapped in quotes
        raise APIError(
            503,
            "auth_misconfigured",
            "APP_PASSWORD_HASH is malformed. Re-run `flask set-password` and paste the line.",
        ) from None
    if not matches:
        raise APIError(401, "invalid_password", "Incorrect password.")
    session.clear()  # fresh session on login (no fixation)
    session.permanent = True
    session[_SESSION_KEY] = _password_fingerprint()


def log_out() -> None:
    session.clear()


LOGIN_PATH = "/login"


def safe_next(target: str | None) -> str:
    """Where to go after logging in: a path on this site only (no open redirect)."""
    # Browsers drop tabs and newlines and read a backslash as "/", so a tab or
    # backslash after the first "/" could turn it into "//other-site".
    if not target or not target.startswith("/") or target.startswith("//"):
        return "/"
    if any(ord(ch) < 0x20 or ch == "\\" for ch in target):
        return "/"
    return target


def login_url(next_path: str) -> str:
    next_path = safe_next(next_path)
    return LOGIN_PATH if next_path == "/" else f"{LOGIN_PATH}?{urlencode({'next': next_path})}"


def init_app(app: Flask) -> None:
    @app.before_request
    def _require_login():
        if request.routing_exception is not None:
            return None  # let 404/405 through unchanged
        if request.endpoint == "static":
            return None
        view = app.view_functions.get(request.endpoint or "")
        if view is None or getattr(view, "_public", False):
            return None
        if is_authenticated():
            return None
        if request.path.startswith("/api/"):
            raise APIError(401, "unauthorized", "Log in first.")
        if request.headers.get("HX-Request"):
            # An htmx call from a page whose session expired: reload into the
            # login page, coming back to the page the user was on.
            here = urlsplit(request.headers.get("HX-Current-URL", "/"))
            path = here.path + (f"?{here.query}" if here.query else "")
            response = app.response_class(status=401)
            response.headers["HX-Redirect"] = login_url(path)
            return response
        return redirect(login_url(request.full_path.rstrip("?")))
