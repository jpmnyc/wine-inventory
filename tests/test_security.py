import pytest
from werkzeug.security import generate_password_hash

from wine import create_app
from wine.security import limiter

LOGIN = "/api/v1/auth/login"
PRIVATE = "/api/v1/_test/write"
XHR = {"X-Requested-With": "XMLHttpRequest"}


@pytest.fixture
def app(app):
    # Stand-in state-changing endpoint until real ones exist (task 3.x).
    app.add_url_rule(PRIVATE, "test_write", lambda: {"ok": True}, methods=["POST", "DELETE"])
    return app


def bad_login(client, ip="10.0.0.1", **environ):
    return client.post(
        LOGIN,
        json={"password": "wrong-password"},
        environ_base={"REMOTE_ADDR": ip, **environ},
    )


# --- Rate limiting -----------------------------------------------------------


def test_sixth_rapid_failed_login_gets_429(client):
    for _ in range(5):
        assert bad_login(client).status_code == 401
    resp = bad_login(client)
    assert resp.status_code == 429
    assert resp.get_json()["error"]["code"] == "too_many_requests"
    assert int(resp.headers["Retry-After"]) > 0


def test_correct_password_blocked_too_once_limited(client, password):
    for _ in range(5):
        bad_login(client)
    resp = client.post(LOGIN, json={"password": password}, environ_base={"REMOTE_ADDR": "10.0.0.1"})
    assert resp.status_code == 429


def test_successful_logins_do_not_count(client, password):
    for _ in range(10):
        resp = client.post(
            LOGIN, json={"password": password}, environ_base={"REMOTE_ADDR": "10.0.0.1"}
        )
        assert resp.status_code == 200


def test_limit_is_per_client_ip(client):
    for _ in range(5):
        bad_login(client, ip="10.0.0.1")
    assert bad_login(client, ip="10.0.0.1").status_code == 429
    assert bad_login(client, ip="10.0.0.2").status_code == 401


def test_forwarded_ip_used_when_behind_one_proxy(tmp_path, password):
    app = create_app(
        {
            "TESTING": True,
            "DATA_DIR": tmp_path,
            "PROXY_FIX_X_FOR": 1,
            "APP_PASSWORD_HASH": generate_password_hash(password, "pbkdf2:sha256:1000"),
        }
    )
    with app.app_context():
        limiter.reset()
    client = app.test_client()
    # All requests arrive from the proxy's address; X-Forwarded-For carries the client.
    for _ in range(5):
        bad_login(client, ip="127.0.0.1", HTTP_X_FORWARDED_FOR="100.64.0.10")
    assert bad_login(client, ip="127.0.0.1", HTTP_X_FORWARDED_FOR="100.64.0.10").status_code == 429
    assert bad_login(client, ip="127.0.0.1", HTTP_X_FORWARDED_FOR="100.64.0.11").status_code == 401


def test_forwarded_header_ignored_without_proxy_config(client):
    # A client can't dodge the limit by inventing X-Forwarded-For values.
    for i in range(5):
        bad_login(client, HTTP_X_FORWARDED_FOR=f"1.2.3.{i}")
    assert bad_login(client, HTTP_X_FORWARDED_FOR="9.9.9.9").status_code == 429


# --- CSRF --------------------------------------------------------------------


def test_form_encoded_post_without_header_rejected(auth_client):
    resp = auth_client.post(PRIVATE, data={"a": "1"})
    assert resp.status_code == 403
    assert resp.get_json()["error"]["code"] == "csrf_failed"


def test_multipart_post_without_header_rejected(auth_client):
    resp = auth_client.post(PRIVATE, data={"a": "1"}, content_type="multipart/form-data")
    assert resp.status_code == 403


def test_text_plain_post_rejected(auth_client):
    resp = auth_client.post(PRIVATE, data='{"a": 1}', content_type="text/plain")
    assert resp.status_code == 403


def test_json_post_allowed(auth_client):
    assert auth_client.post(PRIVATE, json={"a": 1}).status_code == 200


def test_form_post_with_header_allowed(auth_client):
    assert auth_client.post(PRIVATE, data={"a": "1"}, headers=XHR).status_code == 200


def test_bodyless_delete_needs_header(auth_client):
    assert auth_client.delete(PRIVATE).status_code == 403
    assert auth_client.delete(PRIVATE, headers=XHR).status_code == 200


def test_login_form_post_rejected(client, password):
    # Login CSRF: another site can't log a browser into this app.
    resp = client.post(LOGIN, data={"password": password})
    assert resp.status_code == 403


def test_get_requests_unaffected(client):
    assert client.get("/api/v1/health").status_code == 200


def test_csrf_runs_before_login_check(client):
    # Logged out + forged form post: refused as CSRF, without hinting at auth state.
    assert client.post(PRIVATE, data={"a": "1"}).status_code == 403
