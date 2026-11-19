import io

import pytest
from PIL import Image, ImageDraw, ImageFont

from wine.db import db_path
from wine.integrity import _referenced_photos
from wine.models import BottleLot, Capture, StorageUnit, Wine
from wine.services import captures as svc
from wine.services import photos
from wine.services.ocr import LabelText, OCRUnavailable, tesseract_available

XHR = {"X-Requested-With": "XMLHttpRequest"}
CAPTURES = "/api/v1/captures"


def image_bytes(color=(120, 20, 40)):
    buf = io.BytesIO()
    Image.new("RGB", (400, 300), color).save(buf, "JPEG")
    return buf.getvalue()


def snap(api, data=None, **fields):
    """A phone capture: multipart photo + form fields (strings, as a browser sends them)."""
    form = {k: str(v) for k, v in fields.items()}
    form["photo"] = (io.BytesIO(data or image_bytes()), "label.jpg")
    return api.post(CAPTURES, data=form, content_type="multipart/form-data", headers=XHR)


def uploads(tmp_path):
    folder = photos.uploads_dir(tmp_path)
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def set_ocr(session, capture_id, text, vintage_guess=None):
    """Pretend the label was already read (OCR results are cached on the capture)."""
    c = session.get(Capture, capture_id)
    c.ocr_text, c.vintage_guess = text, vintage_guess
    session.commit()


@pytest.fixture
def no_ocr(monkeypatch):
    """Fail loudly if a test unexpectedly runs OCR."""

    def boom(_stream):
        raise AssertionError("OCR should not run")

    monkeypatch.setattr(svc, "read_label", boom)


@pytest.fixture
def cellar(session):
    fridge = StorageUnit(name="SubZero")
    session.add(fridge)
    ridge21 = Wine(
        country="France", producer="Ridge", wine_name="Geyserville", wine_type="red", vintage=2021
    )
    ridge16 = Wine(
        country="France", producer="Ridge", wine_name="Monte Bello", wine_type="red", vintage=2016
    )
    produttori = Wine(
        country="France",
        producer="Produttori del Barbaresco",
        wine_name="Barbaresco",
        wine_type="red",
        vintage=2019,
        barcode="08006063000126",
    )
    bolly = Wine(
        country="France", producer="Bollinger", wine_name="Special Cuvée", wine_type="sparkling"
    )
    ridgeview = Wine(
        country="France", producer="Ridgeview", wine_name="Bloomsbury", wine_type="sparkling"
    )
    session.add_all([ridge21, ridge16, produttori, bolly, ridgeview])
    session.flush()
    session.add_all(
        [
            BottleLot(wine=ridge21, quantity=4),
            BottleLot(wine=produttori, quantity=6),
            BottleLot(wine=bolly, quantity=3),
        ]
    )
    session.commit()
    return {
        "fridge": fridge.id,
        "ridge21": ridge21.id,
        "ridge16": ridge16.id,
        "produttori": produttori.id,
        "bolly": bolly.id,
        "ridgeview": ridgeview.id,
    }


# --- create ---------------------------------------------------------------------------


def test_snap_with_photo_and_fields(api, cellar, tmp_path):
    resp = snap(
        api,
        quantity=3,
        storage_unit_id=cellar["fridge"],
        rack_number=" 4 ",
        note="Chambers St, $29",
        barcode="089819723393",  # UPC-A as scanned
    )
    assert resp.status_code == 201, resp.get_json()
    c = resp.get_json()
    assert c == {
        "id": c["id"],
        "photo_url": c["photo_url"],
        "barcode": "00089819723393",  # stored as a 14-digit GTIN
        "quantity": 3,
        "storage_unit": {"id": cellar["fridge"], "name": "SubZero"},
        "rack_number": "4",
        "producer": None,
        "wine_name": None,
        "vintage": None,
        "note": "Chambers St, $29",
        "captured_at": c["captured_at"],
    }
    assert c["photo_url"].endswith(".jpg") and len(uploads(tmp_path)) == 1
    resp = api.get(c["photo_url"])
    assert resp.status_code == 200
    resp.close()  # file-backed response


def test_snap_defaults_to_one_bottle_and_ignores_empty_fields(api, cellar):
    c = snap(api, rack_number="", note="").get_json()
    assert (c["quantity"], c["rack_number"], c["note"]) == (1, None, None)


def test_json_capture_without_photo_needs_producer(api, cellar):
    resp = api.post(CAPTURES, json={"quantity": 2})
    assert resp.status_code == 400
    assert "producer" in resp.get_json()["error"]["details"]["fields"]

    resp = api.post(CAPTURES, json={"producer": "Arnot-Roberts", "vintage": 2021, "quantity": 2})
    assert resp.status_code == 201
    assert resp.get_json()["photo_url"] is None


@pytest.mark.parametrize(
    ("fields", "field"),
    [
        ({"quantity": "0"}, "quantity"),
        ({"quantity": "lots"}, "quantity"),
        ({"storage_unit_id": "999"}, "storage_unit_id"),
        ({"barcode": "089819723394"}, "barcode"),  # bad check digit
        ({"vintage": "1700"}, "vintage"),
        ({"colour": "red"}, "colour"),  # unknown field
    ],
)
def test_snap_validation_leaves_no_file(api, cellar, tmp_path, fields, field):
    resp = snap(api, **fields)
    assert resp.status_code == 400
    assert field in resp.get_json()["error"]["details"]["fields"]
    assert uploads(tmp_path) == []


def test_snap_rejects_non_image(api, cellar, tmp_path):
    resp = snap(api, data=b"not an image")
    assert resp.status_code == 400
    assert "photo" in resp.get_json()["error"]["details"]["fields"]
    assert uploads(tmp_path) == []


def test_snap_needs_csrf_header(api, cellar):
    resp = api.post(
        CAPTURES,
        data={"photo": (io.BytesIO(image_bytes()), "label.jpg")},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 403


# --- list, totals, storage units --------------------------------------------------------


def test_list_newest_first_with_bottle_total(api, cellar):
    first = snap(api, quantity=3).get_json()["id"]
    second = api.post(CAPTURES, json={"producer": "Wiemer", "quantity": 2}).get_json()["id"]
    body = api.get(CAPTURES).get_json()
    assert [c["id"] for c in body["items"]] == [second, first]
    assert (body["total"], body["bottles"]) == (2, 5)


def test_inbox_bottles_reported_beside_totals(api, cellar):
    snap(api, quantity=3, storage_unit_id=cellar["fridge"])
    totals = api.get("/api/v1/dashboard").get_json()["totals"]
    assert (totals["bottles"], totals["inbox_bottles"]) == (13, 3)  # not added into bottles
    assert api.get("/api/v1/wines").get_json()["inbox_bottles"] == 3
    unit = api.get(f"/api/v1/storage-units/{cellar['fridge']}").get_json()
    assert (unit["bottle_count"], unit["inbox_bottle_count"]) == (0, 3)


def test_deleting_a_storage_unit_clears_it_from_captures(api, session, cellar):
    unit = StorageUnit(name="Garage")
    session.add(unit)
    session.commit()
    c = snap(api, storage_unit_id=unit.id).get_json()
    assert api.delete(f"/api/v1/storage-units/{unit.id}", headers=XHR).status_code == 204
    assert api.get(f"{CAPTURES}/{c['id']}").get_json()["storage_unit"] is None


# --- OCR on first open --------------------------------------------------------------------


def test_ocr_runs_once_and_is_cached(api, cellar, monkeypatch):
    calls = []

    def fake_read(stream):
        calls.append(stream.read(2))  # it's handed the stored JPEG
        return LabelText(text="RIDGE\nGEYSERVILLE\n2022", vintage_guess=2022)

    monkeypatch.setattr(svc, "read_label", fake_read)
    c = snap(api).get_json()
    assert calls == []  # nothing read at capture time
    for _ in range(2):
        ocr = api.get(f"{CAPTURES}/{c['id']}").get_json()["ocr"]
        assert ocr == {"status": "done", "text": "RIDGE\nGEYSERVILLE\n2022", "vintage_guess": 2022}
    assert calls == [b"\xff\xd8"]


def test_ocr_unavailable_is_not_cached(api, cellar, monkeypatch):
    def unavailable(_stream):
        raise OCRUnavailable("Tesseract is not installed on the server.")

    monkeypatch.setattr(svc, "read_label", unavailable)
    c = snap(api).get_json()
    assert api.get(f"{CAPTURES}/{c['id']}").get_json()["ocr"]["status"] == "unavailable"

    monkeypatch.setattr(svc, "read_label", lambda _s: LabelText(text="", vintage_guess=None))
    assert api.get(f"{CAPTURES}/{c['id']}").get_json()["ocr"] == {
        "status": "done",
        "text": "",
        "vintage_guess": None,
    }


def test_capture_without_photo_has_no_ocr(api, cellar, no_ocr):
    c = api.post(CAPTURES, json={"producer": "Wiemer"}).get_json()
    assert api.get(f"{CAPTURES}/{c['id']}").get_json()["ocr"]["status"] == "no_photo"


# --- matches -----------------------------------------------------------------------------


def matches(api, capture_id):
    return [
        (m["kind"], m["matched_on"], m["wine"]["id"])
        for m in api.get(f"{CAPTURES}/{capture_id}").get_json()["matches"]
    ]


def test_barcode_match_same_vintage(api, session, cellar, no_ocr):
    c = snap(api, barcode="8006063000126").get_json()  # EAN-13 form of the stored GTIN
    set_ocr(session, c["id"], "PRODUTTORI DEL\nBARBARESCO\n2019", 2019)
    got = api.get(f"{CAPTURES}/{c['id']}").get_json()["matches"]
    assert got == [
        {
            "kind": "same_wine",
            "matched_on": "barcode",
            "wine": {
                "id": cellar["produttori"],
                "producer": "Produttori del Barbaresco",
                "wine_name": "Barbaresco",
                "vintage": 2019,
                "wine_type": "red",
                "bottles_on_hand": 6,
            },
        }
    ]


def test_label_text_match_other_vintage(api, session, cellar, no_ocr):
    c = snap(api).get_json()
    set_ocr(session, c["id"], "RIDGE\n— GEYSERVILLE —\n2022\nALEXANDER VALLEY", 2022)
    # Ridge Geyserville (name on the label) matches; Monte Bello (name absent) and
    # Ridgeview ("Ridge" is only part of the word) don't.
    assert matches(api, c["id"]) == [("other_vintage", "name", cellar["ridge21"])]


def test_label_text_match_ignores_case_accents_and_line_breaks(api, session, cellar, no_ocr):
    c = snap(api).get_json()
    set_ocr(session, c["id"], "BOLLINGER\nSPECIAL\nCUVEE\nBrut", None)
    assert matches(api, c["id"]) == [("same_wine", "name", cellar["bolly"])]  # NV with NV


def test_typed_producer_and_vintage_match(api, cellar, no_ocr):
    c = api.post(CAPTURES, json={"producer": "ridge", "vintage": 2016}).get_json()
    assert matches(api, c["id"]) == [
        ("same_wine", "name", cellar["ridge16"]),
        ("other_vintage", "name", cellar["ridge21"]),
    ]
    c = api.post(CAPTURES, json={"producer": "Ridge", "wine_name": "Geyserville"}).get_json()
    assert matches(api, c["id"]) == [("other_vintage", "name", cellar["ridge21"])]


def test_no_matches(api, session, cellar, no_ocr):
    c = snap(api).get_json()
    set_ocr(session, c["id"], "DOMAINE DE LA PEPIERE\nClisson\n2O20", 2020)
    assert matches(api, c["id"]) == []


# --- update / delete -----------------------------------------------------------------------


def test_patch_fields(api, cellar):
    c = snap(api).get_json()
    got = api.patch(
        f"{CAPTURES}/{c['id']}",
        json={"quantity": 6, "storage_unit_id": cellar["fridge"], "producer": "Ridge"},
    ).get_json()
    assert (got["quantity"], got["storage_unit"]["name"], got["producer"]) == (
        6,
        "SubZero",
        "Ridge",
    )
    got = api.patch(f"{CAPTURES}/{c['id']}", json={"storage_unit_id": None}).get_json()
    assert got["storage_unit"] is None


def test_patch_cant_leave_capture_unidentifiable(api, cellar):
    c = api.post(CAPTURES, json={"producer": "Wiemer"}).get_json()
    resp = api.patch(f"{CAPTURES}/{c['id']}", json={"producer": None})
    assert resp.status_code == 400
    assert "producer" in resp.get_json()["error"]["details"]["fields"]


def test_delete_removes_photo(api, cellar, tmp_path):
    c = snap(api).get_json()
    assert api.delete(f"{CAPTURES}/{c['id']}", headers=XHR).status_code == 204
    assert uploads(tmp_path) == []
    assert api.get(f"{CAPTURES}/{c['id']}").status_code == 404


# --- processing --------------------------------------------------------------------------


def process(api, capture_id, **body):
    return api.post(f"{CAPTURES}/{capture_id}/process", json=body)


def test_process_into_new_wine(api, session, cellar, tmp_path):
    c = snap(
        api, quantity=3, storage_unit_id=cellar["fridge"], rack_number="2", barcode="089819723393"
    ).get_json()
    photo = uploads(tmp_path)
    resp = process(
        api,
        c["id"],
        wine={
            "producer": "Domaine de la Pépière",
            "wine_name": "Clisson",
            "wine_type": "white",
            "country": "France",
        },
        lot={"purchase_price_cents": 2900},
    )
    assert resp.status_code == 201, resp.get_json()
    body = resp.get_json()
    wine, lot = body["wine"], body["lot"]
    assert (wine["producer"], wine["barcode"]) == ("Domaine de la Pépière", "00089819723393")
    assert wine["label_photo_url"] == c["photo_url"]  # the same file, now the wine's
    assert uploads(tmp_path) == photo
    assert (lot["wine_id"], lot["quantity"], lot["rack_number"]) == (wine["id"], 3, "2")
    assert lot["storage_unit"]["name"] == "SubZero"
    assert lot["purchase_price_cents"] == 2900
    assert api.get(f"{CAPTURES}/{c['id']}").status_code == 404


def test_process_into_existing_wine(api, session, cellar, tmp_path):
    c = snap(api, quantity=2).get_json()
    body = process(api, c["id"], wine_id=cellar["produttori"], lot={"quantity": 1}).get_json()
    assert body["wine"]["id"] == cellar["produttori"]
    assert body["lot"]["quantity"] == 1  # override wins over the capture's 2
    assert body["wine"]["bottles_on_hand"] == 7
    assert body["wine"]["label_photo_url"] == c["photo_url"]  # it had none


def test_process_keeps_existing_label_photo_and_removes_capture_photo(
    api, session, cellar, tmp_path
):
    first = snap(api).get_json()
    process(api, first["id"], wine_id=cellar["ridge21"])
    second = snap(api, data=image_bytes((10, 90, 10))).get_json()
    body = process(api, second["id"], wine_id=cellar["ridge21"]).get_json()
    assert body["wine"]["label_photo_url"] == first["photo_url"]
    assert uploads(tmp_path) == [first["photo_url"].rsplit("/", 1)[1]]


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({}, "wine"),
        (
            {"wine_id": 1, "wine": {"producer": "X", "country": "France", "wine_type": "red"}},
            "wine",
        ),
        ({"wine_id": 999}, "wine_id"),
        ({"wine": {"producer": "X", "country": "France", "wine_type": "orange"}}, "wine_type"),
        (
            {
                "wine": {"producer": "X", "country": "France", "wine_type": "red"},
                "lot": {"storage_unit_id": 999},
            },
            "storage_unit_id",
        ),
        (
            {
                "wine": {"producer": "X", "country": "France", "wine_type": "red"},
                "lot": {"quantity": 0},
            },
            "quantity",
        ),
    ],
)
def test_process_failure_changes_nothing(api, session, cellar, tmp_path, body, field):
    c = snap(api).get_json()
    wines_before = session.query(Wine).count()
    resp = process(api, c["id"], **body)
    assert resp.status_code == 400, resp.get_json()
    assert field in resp.get_json()["error"]["details"]["fields"]
    session.expire_all()
    assert session.query(Wine).count() == wines_before
    assert session.query(BottleLot).count() == 3
    assert api.get(f"{CAPTURES}/{c['id']}").status_code == 200  # still in the Inbox
    assert len(uploads(tmp_path)) == 1


def test_process_unknown_capture(api, cellar):
    assert process(api, 999, wine_id=cellar["ridge21"]).status_code == 404


# --- integrity check knows about capture photos ---------------------------------------------


def test_capture_photos_count_as_referenced(api, migrated_app, cellar, tmp_path):
    c = snap(api).get_json()
    name = c["photo_url"].rsplit("/", 1)[1]
    assert name in _referenced_photos(db_path(tmp_path))


@pytest.mark.skipif(not tesseract_available(), reason="tesseract not installed")
def test_real_ocr_finds_the_wine(api, cellar):
    """End to end: a stored capture photo is read by Tesseract and matched."""
    img = Image.new("RGB", (1200, 900), "white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=72)
    for i, line in enumerate(["RIDGE", "MONTE BELLO", "2016", "SANTA CRUZ"]):
        draw.text((80, 80 + i * 160), line, fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=95)
    c = snap(api, data=buf.getvalue()).get_json()
    got = api.get(f"{CAPTURES}/{c['id']}").get_json()
    assert got["ocr"]["status"] == "done" and got["ocr"]["vintage_guess"] == 2016
    assert matches(api, c["id"]) == [("same_wine", "name", cellar["ridge16"])]


def test_processing_into_a_new_wine_needs_a_country(api, session, cellar):
    c = snap(api, quantity=1).get_json()
    resp = process(api, c["id"], wine={"producer": "Nobody", "wine_type": "red"})
    assert resp.status_code == 400
    assert "wine.country" in resp.get_json()["error"]["details"]["fields"]
    assert api.get(f"{CAPTURES}/{c['id']}").status_code == 200  # still in the Inbox
