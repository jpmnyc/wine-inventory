"""Request-level protections: login rate limiting, CSRF, and proxy headers."""

from flask import Flask, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from werkzeug.middleware.proxy_fix import ProxyFix

from wine.errors import APIError

# Per client IP. Memory storage is per gunicorn worker, so with 2 workers the
# effective ceiling is up to double — acceptable for a household app.
LOGIN_LIMITS = ("5 per minute", "20 per hour")

STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
CSRF_HEADER = "X-Requested-With"

limiter = Limiter(key_func=get_remote_address, storage_uri="memory://", headers_enabled=True)


def only_failed_logins(response) -> bool:
    """Count failed attempts only, so normal logins never lock anyone out."""
    return response.status_code == 401


def login_rate_limit(view):
    """One shared budget for every login form: the API's and the login page's."""
    return limiter.shared_limit(
        ";".join(LOGIN_LIMITS), scope="login", deduct_when=only_failed_logins
    )(view)


def _check_csrf() -> None:
    """Block cross-site form posts, against the JSON API and the pages alike.

    A plain HTML form on another site can only send form/multipart/text bodies
    and can't add custom headers without a CORS preflight (which we never
    allow). So requiring a JSON body *or* the X-Requested-With header — plus
    SameSite=Lax cookies — means a state-changing request came from our own
    pages or a deliberate API client. Multipart uploads must send the header;
    pages send it on every htmx request (hx-headers on <body>), and no page
    form ever posts without htmx.
    """
    if request.method not in STATE_CHANGING_METHODS:
        return
    if request.routing_exception is not None:
        return  # no view will run; let the 404/405 through unchanged
    if request.mimetype == "application/json" or request.headers.get(CSRF_HEADER):
        return
    raise APIError(
        403,
        "csrf_failed",
        f"State-changing requests must send JSON or the {CSRF_HEADER} header.",
    )


def init_app(app: Flask) -> None:
    # Behind Tailscale serve (or any reverse proxy) the client IP arrives in
    # X-Forwarded-For. Trust exactly as many hops as are configured; 0 = none.
    hops = app.config["PROXY_FIX_X_FOR"]
    if hops:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=hops, x_proto=hops)

    limiter.init_app(app)
    app.before_request(_check_csrf)

    @app.after_request
    def _security_headers(response):
        # Browsers must not "sniff" a served file into something executable.
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        return response
