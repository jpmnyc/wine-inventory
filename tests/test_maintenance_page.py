import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from wine.maintenance_page import Handler, parse_bind


@pytest.fixture
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


def fetch(url, method="GET"):
    req = urllib.request.Request(url, method=method)
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req, timeout=5)
    err = exc.value
    body = err.read()
    err.close()
    return err.code, err.headers, body


def test_html_page(server):
    code, headers, body = fetch(server + "/")
    assert code == 503
    assert headers["Content-Type"].startswith("text/html")
    assert headers["Retry-After"] == "3600"
    assert b"<h1>CruControl is offline for maintenance</h1>" in body


@pytest.mark.parametrize("method", ["GET", "POST", "DELETE"])
def test_api_json_and_healthcheck_fails(server, method):
    code, headers, body = fetch(server + "/api/v1/health", method)
    assert code == 503
    assert json.loads(body)["error"]["code"] == "maintenance"


@pytest.mark.parametrize(
    ("bind", "expected"),
    [
        ("127.0.0.1:8000", ("127.0.0.1", 8000)),
        (":9000", ("0.0.0.0", 9000)),
        ("0.0.0.0:80", ("0.0.0.0", 80)),
    ],
)
def test_parse_bind(bind, expected):
    assert parse_bind(bind) == expected
