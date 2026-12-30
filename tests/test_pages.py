"""The page shell (task 10.1): login for pages, CSRF on page routes, fragments, nav."""

import re

import pytest

from wine.auth import safe_next
from wine.errors import APIError
from wine.migrate import upgrade
from wine.models import Capture
from wine.pages.common import form_errors
from wine.validation import ValidationError

XHR = {"X-Requested-With": "XMLHttpRequest"}
HTMX = {**XHR, "HX-Request": "true"}


@pytest.fixture
def app(app):
    upgrade(app)  # pages read from the database

    # Test-only routes, registered before the app handles its first request.
    @app.post("/_test/conflict")
    def conflict():
        raise APIError(409, "conflict", "Someone else changed this.")

    @app.get("/_test/boom")
    def boom():
        raise ValueError("secret internals")

    return app


TABS = [
    "/",
    "/drink-soon",
    "/inbox",
    "/locations",
    "/wines/new",
    "/settings",
    "/capture",
    "/more",
    "/stats",
]


def text(resp):
    return resp.get_data(as_text=True)


# --- signed out -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "location"),
    [
        ("/", "/login"),
        ("/drink-soon", "/login?next=%2Fdrink-soon"),
        ("/inbox?x=1&y=2", "/login?next=%2Finbox%3Fx%3D1%26y%3D2"),
    ],
)
def test_signed_out_page_redirects_to_login(client, path, location):
    resp = client.get(path)
    assert resp.status_code == 302
    assert resp.headers["Location"] == location


def test_every_page_requires_login(app, client):
    public = {"static", "pages.favicon", "pages.login", "pages.login_submit", "pages.logout"}
    pages = [
        r
        for r in app.url_map.iter_rules()
        if not r.rule.startswith("/api/") and r.endpoint not in public and "GET" in r.methods
    ]
    assert pages, "no page routes found"
    for rule in pages:
        path = re.sub(r"<[^>]+>", "1", rule.rule)  # fill path parameters
        resp = client.get(path)
        assert resp.status_code == 302, rule.rule
        assert resp.headers["Location"].startswith("/login")


def test_signed_out_htmx_request_reloads_into_login(client):
    resp = client.get(
        "/inbox", headers={**HTMX, "HX-Current-URL": "https://cellar.example.ts.net/inbox?q=1"}
    )
    assert resp.status_code == 401
    assert resp.headers["HX-Redirect"] == "/login?next=%2Finbox%3Fq%3D1"


def test_static_files_and_manifest_are_public(client):
    for path in [
        "/static/app.css",
        "/static/app.js",
        "/static/manifest.json",
        "/static/icons/icon-192.png",
        "/static/vendor/htmx-2.0.4.min.js",
    ]:
        resp = client.get(path)
        assert resp.status_code == 200, path
        resp.close()
    resp = client.get("/static/manifest.json")
    manifest = resp.get_json()
    resp.close()
    assert manifest["display"] == "standalone" and manifest["start_url"] == "/"


def test_favicon_ico_is_public(client):
    resp = client.get("/favicon.ico")
    assert resp.status_code == 200
    assert resp.data[:4] == b"\x00\x00\x01\x00"  # ICO header
    resp.close()


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        (None, "/"),
        ("", "/"),
        ("/inbox?x=1", "/inbox?x=1"),
        ("https://evil.example/", "/"),
        ("//evil.example/", "/"),
        ("/\\evil.example/", "/"),
        ("/\t/evil.example/", "/"),
        ("inbox", "/"),
    ],
)
def test_next_must_stay_on_this_site(target, expected):
    assert safe_next(target) == expected


# --- logging in -------------------------------------------------------------------------


def test_login_page_full_and_as_fragment(client):
    full = text(client.get("/login?next=/inbox"))
    assert full.startswith("<!doctype html>")
    assert 'id="login-form"' in full and 'value="/inbox"' in full
    assert 'class="topbar"' not in full  # no nav until signed in
    assert "<title>Log in · CruControl</title>" in full and "<h1>CruControl</h1>" in full

    fragment = client.get("/login?next=/inbox", headers=HTMX)
    assert fragment.status_code == 200
    body = text(fragment)
    assert body.lstrip().startswith("<form") and "<html" not in body


def test_wrong_password_rerenders_form_with_error(client):
    resp = client.post("/login", data={"password": "nope", "next": "/inbox"}, headers=HTMX)
    assert resp.status_code == 401
    body = text(resp)
    assert "<html" not in body
    assert 'aria-invalid="true"' in body and "Incorrect password." in body
    assert 'value="/inbox"' in body  # still goes there once right


def test_empty_password_is_422_with_error(client):
    resp = client.post("/login", data={"password": ""}, headers=HTMX)
    assert resp.status_code == 422
    assert "Enter the password." in text(resp)


def test_login_then_navigate(client, password):
    resp = client.post("/login", data={"password": password, "next": "/inbox"}, headers=HTMX)
    assert resp.status_code == 204
    assert resp.headers["HX-Redirect"] == "/inbox"
    assert client.get("/inbox").status_code == 200
    assert client.get("/login").headers["Location"] == "/"  # already signed in


def test_login_ignores_offsite_next(client, password):
    resp = client.post(
        "/login", data={"password": password, "next": "//evil.example"}, headers=HTMX
    )
    assert resp.headers["HX-Redirect"] == "/"


def test_page_and_api_logins_share_one_rate_limit(client):
    for _ in range(3):
        client.post("/api/v1/auth/login", json={"password": "nope"})
    for _ in range(2):
        assert client.post("/login", data={"password": "nope"}, headers=HTMX).status_code == 401
    resp = client.post("/login", data={"password": "nope"}, headers=HTMX)
    assert resp.status_code == 429
    assert resp.headers["HX-Retarget"] == "#flash"


def test_logout(auth_client):
    resp = auth_client.post("/logout", headers=HTMX)
    assert resp.status_code == 204 and resp.headers["HX-Redirect"] == "/login"
    assert auth_client.get("/").status_code == 302


# --- CSRF on page routes ----------------------------------------------------------------


def test_page_post_without_header_refused(auth_client, password):
    # What a form on another site could send: no htmx, no X-Requested-With.
    resp = auth_client.post("/logout")
    assert resp.status_code == 403
    assert resp.mimetype == "text/html"
    assert auth_client.get("/").status_code == 200  # still signed in

    assert auth_client.post("/login", data={"password": password}).status_code == 403


# --- signed in: the shell -----------------------------------------------------------------


@pytest.mark.parametrize("path", TABS)
def test_every_tab_renders(auth_client, path):
    resp = auth_client.get(path)
    assert resp.status_code == 200
    body = text(resp)
    assert 'class="topbar"' in body and 'class="bottombar"' in body
    assert 'hx-headers=\'{"X-Requested-With": "XMLHttpRequest"}\'' in body
    assert 'rel="manifest"' in body


def test_current_tab_is_marked(auth_client):
    body = text(auth_client.get("/drink-soon"))
    assert body.count('aria-current="page"') == 2  # top tab + "More" in the bottom bar
    assert '<a href="/drink-soon" aria-current="page">Drink soon' in body
    assert "<title>Drink soon · CruControl</title>" in body


def test_inbox_tab_shows_capture_count(auth_client, session):
    assert 'class="badge"' not in text(auth_client.get("/"))
    session.add_all([Capture(producer="Ridge", quantity=1), Capture(producer="Vajra", quantity=3)])
    session.commit()
    assert text(auth_client.get("/")).count('<span class="badge">2</span>') == 2


def test_static_urls_are_versioned(auth_client):
    assert "/static/app.css?v=" in text(auth_client.get("/"))


def test_page_scripts_share_one_app_js(auth_client):
    """capture.js and wine_form.js import "./app.js": the import map points it at
    the versioned URL, so it isn't loaded (and its listeners added) twice."""
    body = text(auth_client.get("/capture"))
    (versioned,) = set(re.findall(r"/static/app\.js\?v=\d+", body))
    assert f'{{"imports": {{"/static/app.js": "{versioned}"}}}}' in body


# --- errors on pages ---------------------------------------------------------------------


def test_unknown_page_is_html_404(auth_client):
    resp = auth_client.get("/no-such-page")
    assert resp.status_code == 404
    assert resp.mimetype == "text/html" and "<h1>404</h1>" in text(resp)


def test_htmx_error_lands_in_flash(auth_client):
    resp = auth_client.post("/_test/conflict", headers=HTMX)
    assert resp.status_code == 409
    assert resp.headers["HX-Retarget"] == "#flash"
    assert 'role="alert">Someone else changed this.</p>' in text(resp)


def test_unexpected_page_error_hides_details(app, auth_client):
    app.config["PROPAGATE_EXCEPTIONS"] = False
    resp = auth_client.get("/_test/boom")
    assert resp.status_code == 500
    assert "secret internals" not in text(resp) and "<h1>500</h1>" in text(resp)


def test_api_errors_stay_json(auth_client):
    assert auth_client.get("/api/v1/nope").get_json()["error"]["code"] == "not_found"


# --- the form-errors helper ----------------------------------------------------------------


def test_form_errors_from_service_and_parse_errors():
    assert form_errors(ValidationError("vintage", "too early")) == {"vintage": "too early"}
    exc = APIError(400, "validation_error", "Invalid input.", {"fields": {"quantity": "≥ 1"}})
    assert form_errors(exc) == {"quantity": "≥ 1"}
    with pytest.raises(APIError):
        form_errors(APIError(409, "conflict", "no"))
