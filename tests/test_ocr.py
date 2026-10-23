import io

import pytest
from PIL import Image, ImageDraw, ImageFont

from wine.services.ocr import guess_vintage, tesseract_available

XHR = {"X-Requested-With": "XMLHttpRequest"}
OCR = "/api/v1/ocr/label"
needs_tesseract = pytest.mark.skipif(not tesseract_available(), reason="tesseract not installed")


# --- vintage guessing (pure) ------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("CHÂTEAU MONTROSE\nSaint-Estèphe\n2010\nGrand Cru Classé", 2010),
        ("Ridge\nMonte Bello\n2016\nSanta Cruz Mountains", 2016),
        ("Domaine X\nMillésime 2015\nEst. 1952", 2015),
        ("Since 1985\nReserve\n2019", 2019),  # founding year ignored
        ("Est. 1952\nCuvée Speciale", None),  # only a founding year
        ("Fondée en 1880 ... depuis 1990\nRouge 2018", 2018),
        ("Cosecha 2012\nRioja", 2012),
        ("Vendemmia 2013", 2013),
        ("Jahrgang 2017 Riesling", 2017),
        ("2O18 Pinot Noir", 2018),  # OCR read 0 as O
        ("l995 Vintage Port", 1995),  # OCR read 1 as l
        ("NV Brut\n750ml 12.5% vol", None),
        ("Bottled 2021, vintage 2018", 2018),  # keyword beats recency
        ("2015 ... 2015 ... 2019", 2015),  # most frequent wins
        ("2014 and 2016", 2016),  # tie → most recent
        ("Imported by X, 1899 Broadway", None),  # out of range
        ("Lot 20180412", None),  # part of a longer number
        ("Phone 2020-555-1234", 2020),  # hyphen boundary still a year (best effort)
    ],
)
def test_guess_vintage(text, expected):
    assert guess_vintage(text, max_year=2026) == expected


def test_future_years_ignored():
    assert guess_vintage("Best before 2031\n2019", max_year=2026) == 2019


# --- endpoint -----------------------------------------------------------------------


def label_image(lines, size=(1200, 900)):
    img = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=72)
    y = 80
    for line in lines:
        draw.text((80, y), line, fill="black", font=font)
        y += 140
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def post(api, data, filename="label.png", headers=XHR):
    return api.post(
        OCR,
        data={"photo": (io.BytesIO(data), filename)},
        content_type="multipart/form-data",
        headers=headers,
    )


@needs_tesseract
def test_ocr_reads_label_and_guesses_vintage(api, tmp_path):
    resp = post(api, label_image(["RIDGE", "MONTE BELLO", "2016", "SANTA CRUZ"]))
    assert resp.status_code == 200, resp.get_json()
    body = resp.get_json()
    assert "RIDGE" in body["text"].upper()
    assert "MONTE BELLO" in body["text"].upper()
    assert body["vintage_guess"] == 2016
    assert not (tmp_path / "uploads").exists()  # OCR never stores the image


@needs_tesseract
def test_ocr_on_blank_image(api):
    body = post(api, label_image([])).get_json()
    assert body == {"text": "", "vintage_guess": None}


def test_ocr_rejects_non_image(api):
    resp = post(api, b"not an image", "x.jpg")
    assert resp.status_code == 400
    assert "photo" in resp.get_json()["error"]["details"]["fields"]


def test_ocr_reports_missing_tesseract(api, monkeypatch):
    import pytesseract

    def missing(*args, **kwargs):
        raise pytesseract.TesseractNotFoundError()

    monkeypatch.setattr(pytesseract, "image_to_string", missing)
    resp = post(api, label_image(["X"]))
    assert resp.status_code == 503
    assert resp.get_json()["error"]["code"] == "ocr_unavailable"


def test_ocr_reports_timeout(api, monkeypatch):
    import pytesseract

    def slow(*args, **kwargs):
        raise RuntimeError("Tesseract process timeout")

    monkeypatch.setattr(pytesseract, "image_to_string", slow)
    resp = post(api, label_image(["X"]))
    assert resp.status_code == 503
    assert "too long" in resp.get_json()["error"]["message"]


def test_ocr_requires_csrf_header_and_login(api, client, migrated_app):
    assert post(api, label_image(["X"]), headers={}).status_code == 403
    api.post("/api/v1/auth/logout", headers=XHR)
    assert post(client, label_image(["X"])).status_code == 401


def test_ocr_langs_from_env(monkeypatch):
    from wine.services.ocr import ocr_langs

    monkeypatch.delenv("OCR_LANGS", raising=False)
    assert ocr_langs() == "eng"
    monkeypatch.setenv("OCR_LANGS", "eng+fra")
    assert ocr_langs() == "eng+fra"
