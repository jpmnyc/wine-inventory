"""Single shared-password auth (DESIGN.md "Access Control").

Every `/api/...` route requires a logged-in session unless its view is marked
`@public`. Protection is the default, so new endpoints can't be left open by
forgetting a decorator.
"""

import hashlib
import hmac
from collections.abc import Callable

from flask import Flask, current_app, request, session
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


def init_app(app: Flask) -> None:
    @app.before_request
    def _require_login():
        if not request.path.startswith("/api/"):
            return None
        if request.routing_exception is not None:
            return None  # let 404/405 through unchanged
        view = app.view_functions.get(request.endpoint or "")
        if view is None or getattr(view, "_public", False):
            return None
        if not is_authenticated():
            raise APIError(401, "unauthorized", "Log in first.")
        return None
