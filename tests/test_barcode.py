import io
import json
import urllib.error
from datetime import datetime, timedelta

import pytest

from wine.models import BarcodeCache, Wine
from wine.services import barcode as svc
from wine.services.barcode import Product, ProviderError

# Real, valid check digits.
UPC_A = "012345678905"
EAN_13 = "4006381333931"
EAN_8 = "96385074"


class FakeProvider:
    name = "fake"

    def __init__(self, products=None, error=None):
        self.products = products or {}
        self.error = error
        self.calls = []

    def lookup(self, gtin):
        self.calls.append(gtin)
        if self.error:
            raise self.error
        return self.products.get(gtin)


@pytest.fixture
def provider(app):
    fake = FakeProvider({UPC_A.zfill(14): Product("Ridge", "Monte Bello 2016", {"title": "x"})})
    app.extensions["barcode_provider"] = fake
    return fake


def get(api, code):
    return api.get(f"/api/v1/barcode/{code}")


# --- check digits -----------------------------------------------------------------


@pytest.mark.parametrize("code", [UPC_A, EAN_13, EAN_8, "00012345678905", "0 12345 67890 5"])
def test_valid_codes(code):
    assert len(svc.normalize_gtin(code)) == 14


@pytest.mark.parametrize(
    ("code", "message"),
    [
        ("012345678904", "check digit"),
        ("4006381333932", "check digit"),
        ("12345", "8, 12, 13 or 14"),
        ("01234567890A", "digits only"),
        ("", "is required"),
        (" - ", "is required"),
    ],
)
def test_invalid_codes(code, message):
    with pytest.raises(svc.ValidationError, match=message):
        svc.normalize_gtin(code)


def test_variants_cover_every_length():
    assert svc.gtin_variants(UPC_A.zfill(14)) == [
        "012345678905",
        "0012345678905",
        "00012345678905",
    ]
    assert svc.gtin_variants(EAN_8.zfill(14))[0] == EAN_8


# --- lookup flow ----------------------------------------------------------------------


def test_external_hit_is_returned_and_cached(api, provider):
    body = get(api, UPC_A).get_json()
    assert body == {
        "gtin": "00012345678905",
        "existing_wines": [],
        "found": True,
        "producer": "Ridge",
        "name": "Monte Bello 2016",
        "source": "fake",
        "raw": {"title": "x"},
    }
    again = get(api, "0" + UPC_A).get_json()  # same product written as EAN-13
    assert again["source"] == "cache" and again["producer"] == "Ridge"
    assert provider.calls == ["00012345678905"]


def test_miss_is_cached_too(api, provider):
    assert get(api, EAN_13).get_json()["found"] is False
    assert get(api, EAN_13).get_json()["source"] == "cache"
    assert len(provider.calls) == 1


def test_expired_miss_is_retried(api, provider, session):
    session.add(
        BarcodeCache(
            gtin=EAN_13.zfill(14),
            found=False,
            source="fake",
            fetched_at=datetime.now() - svc.MISS_TTL - timedelta(days=1),
        )
    )
    session.commit()
    provider.products[EAN_13.zfill(14)] = Product("Krug", "Grande Cuvée")
    body = get(api, EAN_13).get_json()
    assert (body["found"], body["producer"], body["source"]) == (True, "Krug", "fake")


def test_wine_in_cellar_returned_without_external_call(api, provider, session):
    session.add_all(
        [
            Wine(
                country="France",
                producer="Ridge",
                wine_name="Monte Bello",
                vintage=2015,
                wine_type="red",
                barcode="0" + UPC_A,
            ),
            Wine(
                country="France",
                producer="Ridge",
                wine_name="Monte Bello",
                vintage=2016,
                wine_type="red",
                barcode=UPC_A,
            ),
        ]
    )
    session.commit()
    body = get(api, UPC_A).get_json()
    assert body["source"] == "cellar"
    assert [w["vintage"] for w in body["existing_wines"]] == [2016, 2015]  # matched across lengths
    assert body["producer"] == "Ridge" and body["name"] == "Monte Bello"
    assert provider.calls == []


def test_provider_failure_is_503_and_not_cached(api, app, session):
    app.extensions["barcode_provider"] = FakeProvider(error=ProviderError("rate limited"))
    resp = get(api, UPC_A)
    assert resp.status_code == 503
    assert resp.get_json()["error"]["code"] == "barcode_lookup_unavailable"
    assert session.get(BarcodeCache, UPC_A.zfill(14)) is None


def test_bad_code_rejected_before_lookup(api, provider):
    resp = get(api, "012345678904")
    assert resp.status_code == 400
    assert "barcode" in resp.get_json()["error"]["details"]["fields"]
    assert provider.calls == []


def test_requires_login(client, migrated_app):
    assert client.get(f"/api/v1/barcode/{UPC_A}").status_code == 401


# --- UPCitemdb client (HTTP mocked) --------------------------------------------------


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def test_upcitemdb_parses_items(monkeypatch):
    seen = {}

    def fake_urlopen(request, timeout):
        seen["url"], seen["timeout"] = request.full_url, timeout
        body = {"code": "OK", "items": [{"brand": " Ridge ", "title": "Monte Bello", "ean": "x"}]}
        return FakeResponse(json.dumps(body).encode())

    monkeypatch.setattr(svc.urllib.request, "urlopen", fake_urlopen)
    product = svc.UpcItemDb().lookup(UPC_A.zfill(14))
    assert product == Product(
        "Ridge", "Monte Bello", {"brand": " Ridge ", "title": "Monte Bello", "ean": "x"}
    )
    assert seen["url"].endswith("upc=012345678905")
    assert seen["timeout"] == svc.TIMEOUT_S


def test_upcitemdb_no_items_is_none(monkeypatch):
    monkeypatch.setattr(
        svc.urllib.request,
        "urlopen",
        lambda request, timeout: FakeResponse(b'{"code": "OK", "items": []}'),
    )
    assert svc.UpcItemDb().lookup(UPC_A.zfill(14)) is None


@pytest.mark.parametrize(
    "failure",
    [
        urllib.error.HTTPError("u", 429, "Too Many Requests", {}, None),
        urllib.error.URLError("no route"),
        TimeoutError(),
    ],
)
def test_upcitemdb_failures_raise_provider_error(monkeypatch, failure):
    def boom(request, timeout):
        raise failure

    monkeypatch.setattr(svc.urllib.request, "urlopen", boom)
    with pytest.raises(ProviderError):
        svc.UpcItemDb().lookup(UPC_A.zfill(14))


def test_upcitemdb_error_code_raises(monkeypatch):
    monkeypatch.setattr(
        svc.urllib.request,
        "urlopen",
        lambda request, timeout: FakeResponse(b'{"code": "EXCEED_LIMIT"}'),
    )
    with pytest.raises(ProviderError, match="EXCEED_LIMIT"):
        svc.UpcItemDb().lookup(UPC_A.zfill(14))
