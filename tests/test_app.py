import pytest

from wine import create_app
from wine.errors import APIError


def test_health(client):
    resp = client.get("/api/v1/health")
    assert resp.status_code == 200
    assert resp.get_json() == {"status": "ok"}


def test_unknown_route_returns_json_404(client):
    resp = client.get("/api/v1/nope")
    assert resp.status_code == 404
    body = resp.get_json()
    assert body["error"]["code"] == "not_found"
    assert set(body["error"]) == {"code", "message", "details"}


def test_wrong_method_returns_json_405(client):
    resp = client.post("/api/v1/health")
    assert resp.status_code == 405
    assert resp.get_json()["error"]["code"] == "method_not_allowed"
    assert "GET" in resp.headers["Allow"]


def test_api_error_shape(app, client):
    @app.get("/boom-api")
    def boom_api():
        raise APIError(409, "conflict", "Already exists", {"field": "name"})

    resp = client.get("/boom-api")
    assert resp.status_code == 409
    assert resp.get_json() == {
        "error": {"code": "conflict", "message": "Already exists", "details": {"field": "name"}}
    }


def test_unexpected_exception_returns_json_500(app, client):
    app.config["PROPAGATE_EXCEPTIONS"] = False

    @app.get("/boom")
    def boom():
        raise ValueError("secret internals")

    resp = client.get("/boom")
    assert resp.status_code == 500
    body = resp.get_json()
    assert body["error"]["code"] == "internal_server_error"
    assert "secret internals" not in resp.get_data(as_text=True)


def test_secret_key_required_outside_dev(monkeypatch):
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.setattr("wine.config.load_dotenv", lambda: None)
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app()
