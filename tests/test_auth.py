from datetime import UTC, datetime, timedelta

import pytest
from werkzeug.security import check_password_hash, generate_password_hash

from wine.auth import public

PRIVATE = "/api/v1/_test/private"
XHR = {"X-Requested-With": "XMLHttpRequest"}
EXPECTED_PUBLIC_ENDPOINTS = {
    "api_v1.health.health",
    "api_v1.auth.login",
    "api_v1.auth.logout",
    "api_v1.auth.me",
    "pages.login",
    "pages.login_submit",
    "pages.logout",
    "pages.favicon",
}


@pytest.fixture
def app(app):
    # A stand-in protected endpoint until real ones exist (task 3.x).
    app.add_url_rule(PRIVATE, "test_private", lambda: {"secret": True})
    return app


@pytest.fixture
def login(client, password):
    def _login(pw=password):
        return client.post("/api/v1/auth/login", json={"password": pw})

    return _login


def test_protected_route_requires_login(client):
    resp = client.get(PRIVATE)
    assert resp.status_code == 401
    assert resp.get_json()["error"]["code"] == "unauthorized"


def test_login_then_access_then_logout(client, login):
    assert client.get("/api/v1/auth/me").get_json() == {"authenticated": False}

    resp = login()
    assert resp.status_code == 200
    assert resp.get_json() == {"authenticated": True}
    assert client.get(PRIVATE).status_code == 200
    assert client.get("/api/v1/auth/me").get_json() == {"authenticated": True}

    assert client.post("/api/v1/auth/logout", headers=XHR).status_code == 200
    assert client.get(PRIVATE).status_code == 401
    assert client.get("/api/v1/auth/me").get_json() == {"authenticated": False}


def test_wrong_password(client, login):
    resp = login("nope-nope-nope")
    assert resp.status_code == 401
    assert resp.get_json()["error"]["code"] == "invalid_password"
    assert client.get(PRIVATE).status_code == 401


@pytest.mark.parametrize("body", [None, {}, {"password": ""}, {"password": 123}, ["x"]])
def test_login_requires_password_field(client, body):
    if body is None:  # no body at all: the header satisfies the CSRF check
        resp = client.post("/api/v1/auth/login", headers=XHR)
    else:
        resp = client.post("/api/v1/auth/login", json=body)
    assert resp.status_code == 400
    assert list(resp.get_json()["error"]["details"]["fields"]) == ["password"]


def test_login_when_no_password_configured(app, client, login):
    app.config["APP_PASSWORD_HASH"] = None
    resp = login()
    assert resp.status_code == 503
    assert resp.get_json()["error"]["code"] == "auth_not_configured"


def test_session_cookie_flags(client, login):
    resp = login()
    cookie = next(c for c in resp.headers.getlist("Set-Cookie") if c.startswith("wine_session="))
    attrs = {part.strip().split("=")[0].lower(): part for part in cookie.split(";")}
    assert "secure" in attrs
    assert "httponly" in attrs
    assert attrs["samesite"].strip().lower() == "samesite=lax"
    expires = datetime.strptime(attrs["expires"].split("=", 1)[1], "%a, %d %b %Y %H:%M:%S GMT")
    remaining = expires.replace(tzinfo=UTC) - datetime.now(UTC)
    assert timedelta(days=29) < remaining <= timedelta(days=30)


def test_changing_password_logs_out_existing_sessions(app, client, login):
    login()
    assert client.get(PRIVATE).status_code == 200
    app.config["APP_PASSWORD_HASH"] = generate_password_hash("a-new-password", "pbkdf2:sha256:1000")
    assert client.get(PRIVATE).status_code == 401
    assert login("a-new-password").status_code == 200
    assert client.get(PRIVATE).status_code == 200


def test_health_is_public(client):
    assert client.get("/api/v1/health").status_code == 200


def test_unknown_route_still_404_when_logged_out(client):
    assert client.get("/api/v1/does-not-exist").status_code == 404


def test_only_expected_endpoints_are_public(app):
    """Guard: adding a @public endpoint must be a deliberate change to this list."""
    public_endpoints = {
        endpoint for endpoint, view in app.view_functions.items() if getattr(view, "_public", False)
    }
    assert public_endpoints == EXPECTED_PUBLIC_ENDPOINTS


def test_every_other_api_endpoint_requires_login(app, client, login):
    for rule in app.url_map.iter_rules():
        if not rule.rule.startswith("/api/") or rule.endpoint in EXPECTED_PUBLIC_ENDPOINTS:
            continue
        method = next(m for m in rule.methods if m not in {"HEAD", "OPTIONS"})
        url = rule.rule.replace("<", "").replace(">", "")  # crude: fills path params with names
        resp = client.open(url, method=method, headers=XHR)
        assert resp.status_code in {401, 404}, f"{method} {rule.rule} -> {resp.status_code}"


def test_public_decorator_marks_view():
    @public
    def view():
        return "x"

    assert view._public is True


def test_set_password_cli_prints_working_hash(app):
    result = app.test_cli_runner().invoke(
        args=["set-password"], input="hunter2hunter2\nhunter2hunter2\n"
    )
    assert result.exit_code == 0, result.output
    line = next(ln for ln in result.output.splitlines() if ln.startswith("APP_PASSWORD_HASH="))
    hashed = line.removeprefix("APP_PASSWORD_HASH='").removesuffix("'")
    assert hashed.startswith("scrypt:")
    assert check_password_hash(hashed, "hunter2hunter2")
    assert "hunter2hunter2" not in result.output.replace("hunter2hunter2\n", "", 2)


def test_set_password_cli_rejects_short_password(app):
    result = app.test_cli_runner().invoke(args=["set-password"], input="short\nshort\n")
    assert result.exit_code != 0
    assert "at least 8" in result.output


def test_malformed_hash_is_503_not_500(app, client):
    app.config["APP_PASSWORD_HASH"] = "'scrypt:32768:8:1$abc$def'"
    resp = client.post("/api/v1/auth/login", json={"password": "anything-at-all"})
    assert resp.status_code == 503
    assert resp.get_json()["error"]["code"] == "auth_misconfigured"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("'abc$def'", "abc$def"),
        ('"abc"', "abc"),
        ("abc", "abc"),
        ("'abc", "'abc"),
        ("''", ""),
        ("'", "'"),
    ],
)
def test_env_strips_one_pair_of_matching_quotes(monkeypatch, raw, expected):
    from wine.config import env

    monkeypatch.setenv("WINE_TEST_VAR", raw)
    assert env("WINE_TEST_VAR") == expected


def test_quoted_hash_in_environment_works(monkeypatch, tmp_path, password):
    from werkzeug.security import generate_password_hash

    from wine import create_app

    monkeypatch.setenv(
        "APP_PASSWORD_HASH", "'" + generate_password_hash(password, "pbkdf2:sha256:1000") + "'"
    )
    app = create_app({"TESTING": True, "DATA_DIR": tmp_path})
    resp = app.test_client().post("/api/v1/auth/login", json={"password": password})
    assert resp.status_code == 200
