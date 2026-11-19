from datetime import date

import pytest

from wine.models import BottleLot, Wine

URL = "/api/v1/settings"
XHR = {"X-Requested-With": "XMLHttpRequest"}
Y = date.today().year


def test_defaults(api):
    assert api.get(URL).get_json() == {
        "alert_email": None,
        "drink_soon_years": 1,
        "weekly_digest_enabled": True,
        "digest_when_empty": False,
        "mail_configured": False,
    }


def test_patch_and_persist(api):
    resp = api.patch(URL, json={"alert_email": " me@example.com ", "drink_soon_years": 3})
    assert resp.status_code == 200
    assert resp.get_json()["alert_email"] == "me@example.com"
    got = api.get(URL).get_json()
    assert (got["alert_email"], got["drink_soon_years"], got["weekly_digest_enabled"]) == (
        "me@example.com",
        3,
        True,
    )
    assert api.patch(URL, json={"alert_email": None}).get_json()["alert_email"] is None


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"alert_email": "not-an-email"}, "alert_email"),
        ({"alert_email": "a@b"}, "alert_email"),
        ({"alert_email": "two words@example.com"}, "alert_email"),
        ({"drink_soon_years": -1}, "drink_soon_years"),
        ({"drink_soon_years": 11}, "drink_soon_years"),
        ({"drink_soon_years": "2"}, "drink_soon_years"),
        ({"weekly_digest_enabled": "yes"}, "weekly_digest_enabled"),
        ({"weekly_digest_enabled": None}, "weekly_digest_enabled"),
        ({"smtp_password": "x"}, "smtp_password"),
    ],
)
def test_validation(api, body, field):
    resp = api.patch(URL, json=body)
    assert resp.status_code == 400
    assert field in resp.get_json()["error"]["details"]["fields"]


def test_horizon_setting_drives_drink_status(api, session):
    wine = Wine(
        country="France",
        producer="Jamet",
        wine_type="red",
        drink_from_year=Y - 5,
        drink_to_year=Y + 3,
    )
    session.add(wine)
    session.flush()
    session.add(BottleLot(wine_id=wine.id, quantity=1))
    session.commit()

    def status():
        return api.get(f"/api/v1/wines/{wine.id}").get_json()["drink_status"]

    soon = {"drink_status": "drink_soon"}
    assert status() == "ready"
    assert api.get("/api/v1/wines", query_string=soon).get_json()["total"] == 0

    api.patch(URL, json={"drink_soon_years": 3})
    assert status() == "drink_soon"
    assert api.get("/api/v1/wines", query_string=soon).get_json()["total"] == 1
    assert api.get("/api/v1/dashboard").get_json()["drink_soon"]["total"] == 1


# --- test email ---------------------------------------------------------------------


def test_test_email_sends(api, smtp):
    api.patch(URL, json={"alert_email": "me@example.com"})
    assert api.get(URL).get_json()["mail_configured"] is True
    resp = api.post(f"{URL}/test-email", headers=XHR)
    assert resp.status_code == 200
    assert resp.get_json() == {"sent_to": "me@example.com"}
    (sent,) = smtp.sent
    assert sent["msg"]["To"] == "me@example.com"
    assert sent["msg"]["Subject"] == "Wine inventory: test email"
    assert sent["tls"] is True and sent["user"] == "me@example.com"


def test_port_465_uses_implicit_tls(api, app, smtp):
    app.config["SMTP_PORT"] = 465
    api.patch(URL, json={"alert_email": "me@example.com"})
    api.post(f"{URL}/test-email", headers=XHR)
    assert smtp.sent[0]["port"] == 465 and smtp.sent[0]["tls"] is False


def test_test_email_needs_address(api, smtp):
    resp = api.post(f"{URL}/test-email", headers=XHR)
    assert resp.status_code == 400
    assert "alert_email" in resp.get_json()["error"]["details"]["fields"]


def test_test_email_without_smtp_config(api):
    api.patch(URL, json={"alert_email": "me@example.com"})
    resp = api.post(f"{URL}/test-email", headers=XHR)
    assert resp.status_code == 503
    assert resp.get_json()["error"]["code"] == "mail_not_configured"


def test_test_email_server_failure(api, smtp):
    import smtplib

    smtp.fail_with = smtplib.SMTPAuthenticationError(535, b"bad credentials")
    api.patch(URL, json={"alert_email": "me@example.com"})
    resp = api.post(f"{URL}/test-email", headers=XHR)
    assert resp.status_code == 502
    assert "SMTPAuthenticationError" in resp.get_json()["error"]["details"]["reason"]


def test_test_email_rate_limited(api, smtp):
    api.patch(URL, json={"alert_email": "me@example.com"})
    codes = [api.post(f"{URL}/test-email", headers=XHR).status_code for _ in range(6)]
    assert codes == [200] * 5 + [429]


def test_requires_login(client, migrated_app):
    assert client.get(URL).status_code == 401
