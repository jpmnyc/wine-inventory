"""Capture on the phone (task 10.8): snap, bottles and location, Save next / Save and finish."""

import html
import io
import re

import pytest
from PIL import Image
from sqlalchemy import select

from wine.models import Capture, StorageUnit
from wine.services import photos

IPHONE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 19_1 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/19.1 Mobile/15E148 Safari/604.1"
)
HTMX = {"HX-Request": "true", "X-Requested-With": "XMLHttpRequest", "User-Agent": IPHONE}


def text(resp):
    return re.sub(r"\s+", " ", html.unescape(resp.get_data(as_text=True)))


def jpeg():
    buf = io.BytesIO()
    Image.new("RGB", (400, 300), (120, 20, 40)).save(buf, "JPEG")
    return buf.getvalue()


def save(api, photo=True, **fields):
    form = {"quantity": "1", "then": "next"} | {k: str(v) for k, v in fields.items()}
    if photo:
        form["photo"] = (io.BytesIO(jpeg() if photo is True else photo), "label.jpg")
    return api.post("/capture", data=form, content_type="multipart/form-data", headers=HTMX)


def captures(session):
    session.expire_all()
    return list(session.scalars(select(Capture).order_by(Capture.id)))


def selected_unit(body):
    match = re.search(r'<option value="(\d*)" selected>', body)
    return match and match.group(1)


@pytest.fixture
def units(session):
    fridge, basement = StorageUnit(name="SubZero"), StorageUnit(name="Basement")
    session.add_all([fridge, basement])
    session.commit()
    return {"fridge": fridge.id, "basement": basement.id}


def test_page_starts_at_one_bottle_and_no_location(api, units):
    body = text(api.get("/capture", headers={"User-Agent": IPHONE}))
    assert 'capture="environment"' in body and 'id="f-quantity" value="1"' in body
    assert "SubZero" in body and "Basement" in body and selected_unit(body) is None
    assert "Save, next bottle" in body and "Save and finish" in body
    assert 'href="/capture" aria-current="page"' in body  # the bottom bar's tab


def test_a_mixed_case_goes_to_the_inbox(api, session, units, tmp_path):
    """Three different bottles in a row: the location carries over, bottles go back to one."""
    resp = save(
        api, quantity=2, storage_unit_id=units["basement"], rack_number="B4",
        note="Chambers St, $29", barcode="089819723393",
    )  # fmt: skip
    assert resp.status_code == 204 and resp.headers["HX-Redirect"] == "/capture"

    body = text(api.get("/capture"))
    assert "Saved 2 bottles to the Inbox. Next bottle." in body
    assert 'id="f-quantity" value="1"' in body and 'value="B4"' in body
    assert selected_unit(body) == str(units["basement"])

    assert (
        save(api, quantity=2, storage_unit_id=units["basement"], rack_number="B4").status_code
        == 204
    )
    resp = save(api, quantity=1, storage_unit_id=units["basement"], rack_number="B4", then="finish")
    assert resp.status_code == 204 and resp.headers["HX-Redirect"] == "/inbox"

    first, second, third = captures(session)
    assert (first.quantity, first.storage_unit_id, first.rack_number) == (
        2,
        units["basement"],
        "B4",
    )
    assert first.note == "Chambers St, $29" and first.barcode == "00089819723393"
    assert second.barcode is None and second.note is None and third.quantity == 1
    stored = {p.name for p in photos.uploads_dir(tmp_path).iterdir()}
    assert {c.photo_path.rsplit("/", 1)[-1] for c in (first, second, third)} == stored
    assert all(c.ocr_text is None for c in (first, second, third))  # read later, in the Inbox

    inbox = text(api.get("/inbox"))
    assert "Saved 1 bottle to the Inbox." in inbox and "Chambers St, $29" in inbox


def test_finish_puts_bottles_back_to_one_and_keeps_the_location(api, units):
    save(api, quantity=6, storage_unit_id=units["fridge"], rack_number="3", then="finish")
    body = text(api.get("/capture"))
    assert 'id="f-quantity" value="1"' in body
    assert selected_unit(body) == str(units["fridge"]) and 'value="3"' in body


def test_location_is_shared_with_the_add_wine_form(api, units):
    save(api, storage_unit_id=units["fridge"], rack_number="7")
    body = text(api.get("/wines/new"))
    assert selected_unit(body) == str(units["fridge"]) and 'value="7"' in body


def test_no_location_is_fine(api, session, units):
    assert save(api, storage_unit_id="", rack_number="").status_code == 204
    (capture,) = captures(session)
    assert capture.storage_unit_id is None and capture.rack_number is None


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"photo": False}, "Take a photo of the label first."),
        ({"quantity": "0"}, "Enter a number of bottles."),
        ({"quantity": "two"}, "Enter a number of bottles."),
        ({"storage_unit_id": "fridge"}, "Pick a location from the list."),
        ({"barcode": "089819723394"}, "Barcode check digit doesn't match (misread scan?)."),
        ({"photo": b"not an image"}, "Photo must be a JPEG, PNG, HEIC or WebP image."),
    ],
)
def test_problems_go_to_the_message_area_and_nothing_is_saved(
    api, session, units, tmp_path, fields, message
):
    resp = save(api, **fields)
    assert resp.status_code == 400
    assert resp.headers["HX-Retarget"] == "#flash"  # the form, and its photo, stay put
    assert message in text(resp)
    assert captures(session) == []
    uploads = photos.uploads_dir(tmp_path)
    assert not uploads.exists() or not any(uploads.iterdir())


def test_barcode_library_is_served_from_the_app(api):
    """Vendored, not from a CDN: the module, its shared chunk and the wasm."""
    vendor = "/static/vendor/zxing-wasm-3.1.6/"
    for url, mimetype in [
        (vendor + "es/reader/index.js", "text/javascript"),
        (vendor + "es/share.js", "text/javascript"),
        (vendor + "reader/zxing_reader.wasm", "application/wasm"),
    ]:
        with api.get(url) as resp:  # static files are streamed: close them
            assert resp.status_code == 200 and resp.mimetype == mimetype, url
    with api.get("/static/capture.js") as resp:
        assert "./vendor/zxing-wasm-3.1.6/" in resp.get_data(as_text=True)
