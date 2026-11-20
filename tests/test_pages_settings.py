"""Settings, storage units and grapes (task 10.9): everything the Settings API exposes."""

import html
import re
import zipfile
from io import BytesIO

import pytest

from wine.backup import run_backup
from wine.models import BottleLot, Capture, StorageUnit, Varietal, Wine, WineVarietal
from wine.services.settings import get_settings

HTMX = {"HX-Request": "true", "X-Requested-With": "XMLHttpRequest"}
SETTINGS_FORM = {
    "alert_email": "me@example.com",
    "drink_soon_years": "3",
    "weekly_digest_enabled": "1",
}


def text(resp):
    return re.sub(r"\s+", " ", html.unescape(resp.get_data(as_text=True)))


def checked(body, name):
    return re.search(rf'name="{name}" value="1" checked', body) is not None


# --- alert settings ----------------------------------------------------------------------


def test_page_shows_the_defaults(api):
    body = text(api.get("/settings"))
    assert 'name="alert_email" id="f-alert_email" value=""' in body
    assert 'name="drink_soon_years" id="f-drink_soon_years" value="1"' in body
    assert checked(body, "weekly_digest_enabled") and not checked(body, "digest_when_empty")
    assert "Email isn't set up on the server" in body  # no SMTP_* in the test config
    assert "Send a test email</button>" in body and "disabled>Send a test email" in body
    assert "No automatic backup has been made yet" in body


def test_save_every_setting(api, session):
    resp = api.put("/settings", data=SETTINGS_FORM | {"digest_when_empty": "1"}, headers=HTMX)
    assert resp.status_code == 200 and "Saved." in text(resp)
    saved = get_settings(session)
    assert (saved.alert_email, saved.drink_soon_years) == ("me@example.com", 3)
    assert saved.weekly_digest_enabled and saved.digest_when_empty

    # Unticked boxes and an empty address are sent as absent / blank: all off.
    resp = api.put("/settings", data={"alert_email": " ", "drink_soon_years": "0"}, headers=HTMX)
    assert resp.status_code == 200
    session.expire_all()
    saved = get_settings(session)
    assert saved.alert_email is None and saved.drink_soon_years == 0
    assert not saved.weekly_digest_enabled and not saved.digest_when_empty
    body = text(api.get("/settings"))
    assert not checked(body, "weekly_digest_enabled") and 'value="0"' in body


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("alert_email", "not-an-email", "Must be an email address."),
        ("drink_soon_years", "11", "Must be a whole number from 0 to 10."),
        ("drink_soon_years", "two", "Enter a whole number from 0 to 10."),
    ],
)
def test_bad_input_rerenders_the_form_and_saves_nothing(api, session, field, value, message):
    resp = api.put("/settings", data=SETTINGS_FORM | {field: value}, headers=HTMX)
    assert resp.status_code == 422
    body = text(resp)
    assert message in body and f'value="{value}"' in body  # what was typed stays
    assert get_settings(session).alert_email is None


def test_test_email_from_the_page(api, smtp):
    api.put("/settings", data=SETTINGS_FORM, headers=HTMX)
    body = text(api.get("/settings"))
    assert "Email isn't set up" not in body and "disabled>Send a test email" not in body
    resp = api.post("/settings/test-email", headers=HTMX)
    assert resp.status_code == 200 and resp.headers["HX-Retarget"] == "#flash"
    assert "Sent a test email to me@example.com." in text(resp)
    assert 'class="flash"' in resp.get_data(as_text=True)  # not styled as an error
    (sent,) = smtp.sent
    assert sent["msg"]["To"] == "me@example.com"


def test_test_email_problems_go_to_the_message_area(api, smtp):
    resp = api.post("/settings/test-email", headers=HTMX)
    assert resp.status_code == 400 and "Set an alert email address first." in text(resp)
    assert resp.headers["HX-Retarget"] == "#flash" and "flash-error" in text(resp)


# --- backup --------------------------------------------------------------------------------


def test_backup_link_downloads_a_zip(api, tmp_path):
    body = text(api.get("/settings"))
    assert 'href="/api/v1/backup/download" download' in body
    with api.get("/api/v1/backup/download") as resp:  # a plain link: no htmx headers
        assert resp.status_code == 200 and resp.mimetype == "application/zip"
        assert "wine.db" in zipfile.ZipFile(BytesIO(resp.get_data())).namelist()


def test_latest_backup_is_shown(api, migrated_app, tmp_path):
    with migrated_app.app_context():
        run_backup(tmp_path)
    body = text(api.get("/settings"))
    assert "Automatic copies are made hourly" in body and "1 kept." in body


# --- storage units and grapes ------------------------------------------------------------------


@pytest.fixture
def cellar(session):
    fridge, basement, garage = (StorageUnit(name=n) for n in ("SubZero", "Basement", "Garage"))
    syrah, gamay = Varietal(name="Syrah"), Varietal(name="Gamay")
    wine = Wine(producer="Jamet", wine_type="red", country="France", vintage=2019)
    session.add_all([fridge, basement, garage, syrah, gamay, wine])
    session.flush()
    session.add_all(
        [
            WineVarietal(wine=wine, varietal=syrah),
            BottleLot(wine=wine, quantity=3, storage_unit=fridge),
            BottleLot(wine=wine, quantity=0, storage_unit=basement),
            Capture(photo_path="uploads/x.jpg", quantity=2, storage_unit=garage),
        ]
    )
    session.commit()
    return {"fridge": fridge.id, "basement": basement.id, "garage": garage.id,
            "syrah": syrah.id, "gamay": gamay.id}  # fmt: skip


def row(body, name):
    """One list row's HTML, from its name to the next row."""
    match = re.search(rf'<span class="ref-name">{name}</span>(.*?)</li>', body)
    assert match, name
    return match.group(1)


def test_settings_links_to_both_lists(api):
    body = text(api.get("/settings"))
    assert 'href="/storage"' in body and 'href="/varietals"' in body


def test_storage_list_shows_what_uses_each_unit(api, cellar):
    body = text(api.get("/storage"))
    assert "3 bottles" in row(body, "SubZero")
    assert "empty now, but 1 lot still points here" in row(body, "Basement")
    assert "not used · 2 in the Inbox" in row(body, "Garage")
    # Lots block delete, even empty ones; Inbox bottles don't (they're cleared).
    assert 'disabled title="In use' in row(body, "SubZero")
    assert 'disabled title="In use' in row(body, "Basement")
    assert "disabled" not in row(body, "Garage")
    assert 'hx-confirm="Delete Garage? Its 2 Inbox bottles will have no location."' in body


def test_grape_list_shows_wine_counts(api, cellar):
    body = text(api.get("/varietals"))
    assert "1 wine" in row(body, "Syrah") and 'disabled title="In use' in row(body, "Syrah")
    assert "not used" in row(body, "Gamay") and "disabled" not in row(body, "Gamay")
    assert 'href="/settings" aria-current="page"' in text(api.get("/varietals"))


@pytest.mark.parametrize("path", ["/storage", "/varietals"])
def test_add(api, session, cellar, path):
    resp = api.post(path, data={"name": "  Cave   two "}, headers=HTMX)
    assert resp.status_code == 200
    body = text(resp)
    assert "Added Cave two." in body and '<span class="ref-name">Cave two</span>' in body
    assert 'hx-swap-oob="true"' in body  # the message comes along with the list


@pytest.mark.parametrize(
    ("path", "name", "message"),
    [
        ("/storage", "subzero", "A storage unit named 'SubZero' already exists."),
        ("/varietals", "SYRAH", "A grape named 'Syrah' already exists."),
        ("/varietals", "   ", "Enter a name."),
        ("/varietals", "x" * 101, "The name must be at most 100 characters."),
    ],
)
def test_add_problems_show_under_the_box(api, session, cellar, path, name, message):
    before = session.query(Varietal).count() + session.query(StorageUnit).count()
    resp = api.post(path, data={"name": name}, headers=HTMX)
    assert resp.status_code == 422
    body = text(resp)
    assert f'<small class="error" id="e-new">{message}</small>' in body
    assert session.query(Varietal).count() + session.query(StorageUnit).count() == before


def test_rename(api, session, cellar):
    edit = text(api.get(f"/storage?edit={cellar['fridge']}", headers=HTMX))
    assert f'hx-patch="/storage/{cellar["fridge"]}"' in edit and 'value="SubZero"' in edit

    resp = api.patch(f"/storage/{cellar['fridge']}", data={"name": "Wine fridge"}, headers=HTMX)
    assert resp.status_code == 200 and "Renamed to Wine fridge." in text(resp)
    assert "hx-patch" not in text(resp)  # back to the plain list
    session.expire_all()
    assert session.get(StorageUnit, cellar["fridge"]).name == "Wine fridge"


def test_rename_to_a_taken_name_keeps_the_form_open(api, session, cellar):
    resp = api.patch(f"/varietals/{cellar['gamay']}", data={"name": "syrah"}, headers=HTMX)
    assert resp.status_code == 422
    body = text(resp)
    assert f'hx-patch="/varietals/{cellar["gamay"]}"' in body and 'value="syrah"' in body
    assert "A grape named 'Syrah' already exists." in body
    session.expire_all()
    assert session.get(Varietal, cellar["gamay"]).name == "Gamay"


def test_delete_unused(api, session, cellar):
    resp = api.delete(f"/storage/{cellar['garage']}", headers=HTMX)
    assert resp.status_code == 200 and "Deleted Garage." in text(resp)
    session.expire_all()
    assert session.get(StorageUnit, cellar["garage"]) is None
    capture = session.query(Capture).one()
    assert capture.storage_unit_id is None  # the Inbox bottle loses its location only


def test_delete_in_use_is_refused_in_the_message_area(api, session, cellar):
    resp = api.delete(f"/varietals/{cellar['syrah']}", headers=HTMX)
    assert resp.status_code == 409 and resp.headers["HX-Retarget"] == "#flash"
    assert "'Syrah' is used by 1 wine and can't be deleted." in text(resp)
    session.expire_all()
    assert session.get(Varietal, cellar["syrah"]) is not None
