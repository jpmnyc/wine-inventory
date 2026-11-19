"""The Inbox (task 10.5): every capture shape from 9.2's tests processed from the page."""

import html
import io
import re
import time
from datetime import datetime

import pytest
from PIL import Image

from wine.models import BottleLot, Capture, StorageUnit, Varietal, Wine, WineVarietal
from wine.pages.display import printed_barcode
from wine.services import captures as capture_svc
from wine.services import photos
from wine.services.ocr import LabelText, OCRUnavailable

HTMX = {"HX-Request": "true", "X-Requested-With": "XMLHttpRequest"}
LOT_FIELDS = ("quantity", "price", "purchase_date", "purchase_source", "storage_unit_id")


def text(resp):
    return html.unescape(resp.get_data(as_text=True))


def flat(body):
    """The page with runs of whitespace collapsed, for text that wraps in the HTML."""
    return re.sub(r"\s+", " ", body)


def jpeg():
    buf = io.BytesIO()
    Image.new("RGB", (400, 300), (120, 20, 40)).save(buf, "JPEG")
    return buf.getvalue()


def snap(api, **fields):
    """A phone capture through the API, as 10.8's page will send it."""
    form = {k: str(v) for k, v in fields.items()}
    form["photo"] = (io.BytesIO(jpeg()), "label.jpg")
    resp = api.post("/api/v1/captures", data=form, content_type="multipart/form-data", headers=HTMX)
    assert resp.status_code == 201, resp.get_json()
    return resp.get_json()["id"]


def typed(api, **fields):
    """A capture typed during a stock count: no photo."""
    resp = api.post("/api/v1/captures", json=fields, headers=HTMX)
    assert resp.status_code == 201, resp.get_json()
    return resp.get_json()["id"]


@pytest.fixture
def ocr(monkeypatch):
    """What the label "says": set ocr.result before opening a capture."""

    class Fake:
        result = LabelText("", None)
        calls = 0

        def __call__(self, _stream):
            self.calls += 1
            if isinstance(self.result, Exception):
                raise self.result
            return self.result

    fake = Fake()
    monkeypatch.setattr(capture_svc, "read_label", fake)
    return fake


@pytest.fixture
def cellar(session):
    fridge = StorageUnit(name="SubZero")
    zin = Varietal(name="Zinfandel")
    ridge21 = Wine(
        producer="Ridge", wine_name="Geyserville", wine_type="red", vintage=2021,
        country="USA", region="Sonoma County", volume_ml=750, abv=14.5, drink_to_year=2035,
    )  # fmt: skip
    ridge16 = Wine(
        producer="Ridge", wine_name="Monte Bello", wine_type="red", vintage=2016,
        country="USA", region="Santa Cruz Mountains",
    )  # fmt: skip
    produttori = Wine(
        producer="Produttori del Barbaresco", wine_name="Barbaresco", wine_type="red",
        vintage=2019, country="Italy", barcode="08006063000126",
    )  # fmt: skip
    session.add_all([fridge, zin, ridge21, ridge16, produttori])
    session.flush()
    session.add(WineVarietal(wine=ridge16, varietal=zin, percentage=70, position=0))
    session.add_all([BottleLot(wine=ridge21, quantity=4), BottleLot(wine=produttori, quantity=6)])
    session.commit()
    return {
        "fridge": fridge.id,
        "ridge21": ridge21.id,
        "ridge16": ridge16.id,
        "produttori": produttori.id,
    }


def lots_of(session, wine_id):
    session.expire_all()
    return sorted(session.get(Wine, wine_id).lots, key=lambda lot: lot.id)


def gone(session, capture_id):
    session.expire_all()
    return session.get(Capture, capture_id) is None


def match_button(body, wine_id):
    return re.search(rf"<button[^>]*\"wine_id\": \"{wine_id}\"[^>]*>([^<]*)</button>", body)


# --- the list ---------------------------------------------------------------------------------


def test_empty_inbox(auth_client, cellar):
    body = text(auth_client.get("/inbox"))
    assert "<title>Inbox · CruControl</title>" in body and "Nothing to process." in body


def test_list_shows_what_each_capture_knows(api, cellar):
    snap(
        api, quantity=3, storage_unit_id=cellar["fridge"], rack_number="2", note="Chambers St, $29"
    )
    snap(api, barcode="089819723393")
    typed(api, producer="Wiemer", wine_name="Magdalena", vintage=2020, quantity=2)
    body = text(api.get("/inbox"))
    assert (
        "<span><strong>3</strong> captures</span> <span><strong>6</strong> bottles waiting"
        in flat(body)
    )
    assert "Label photo" in body and "SubZero · 2" in body and "Chambers St, $29" in body
    assert "Barcode 089819723393" in body  # as printed, not the stored 14 digits
    assert '<span class="producer">Wiemer</span> <span class="name">Magdalena</span> 2020' in body
    rows = re.findall(r'<tr data-href="(/inbox/\d+)">', body)
    assert len(rows) == 3 and rows[0].endswith(str(max(int(r.split("/")[-1]) for r in rows)))


def test_inbox_badge_and_cellar_link(api, cellar):
    snap(api, quantity=2)
    body = text(api.get("/"))
    assert '<span class="badge">1</span>' in body
    assert 'href="/inbox">+ 2 in the Inbox' in body


# --- photo with a barcode that's already in the cellar: one click -----------------------------


def test_barcode_match_adds_the_bottles_in_one_click(api, session, cellar, ocr, tmp_path):
    ocr.result = LabelText("PRODUTTORI DEL BARBARESCO\n2019", 2019)  # same vintage: same wine
    cid = snap(api, barcode="8006063000126", quantity=2, storage_unit_id=cellar["fridge"])
    body = text(api.get(f"/inbox/{cid}"))
    assert "Produttori del Barbaresco" in body and "6 on hand · same barcode" in flat(body)
    button = match_button(body, cellar["produttori"])
    assert button and button.group(1) == "Add these bottles to this wine"
    for name in LOT_FIELDS:
        assert f"#wine-form [name={name}]" in body  # sends the form's bottle fields

    form = {"wine_id": str(cellar["produttori"]), "quantity": "2", "price": "32",
            "storage_unit_id": str(cellar["fridge"]), "rack_number": ""}  # fmt: skip
    resp = api.post(f"/inbox/{cid}/process", data=form, headers=HTMX)
    assert resp.status_code == 204 and resp.headers["HX-Redirect"] == "/inbox"
    new = lots_of(session, cellar["produttori"])[-1]
    assert (new.quantity, new.purchase_price_cents, new.storage_unit_id) == (
        2,
        3200,
        cellar["fridge"],
    )
    assert gone(session, cid)
    wine = session.get(Wine, cellar["produttori"])
    assert wine.label_photo_path  # the capture's photo became the label photo
    assert "Added 2 bottles of Produttori del Barbaresco Barbaresco 2019." in text(
        api.get("/inbox")
    )


def test_barcode_alone_doesnt_say_which_vintage(api, cellar, ocr):
    cid = snap(api, barcode="8006063000126")  # nothing read or typed gives the vintage
    body = text(api.get(f"/inbox/{cid}"))
    assert "same barcode, vintage not known yet" in flat(body)
    assert match_button(body, cellar["produttori"]) is None
    assert f"?like={cellar['produttori']}" in body


def test_one_click_with_bad_bottle_fields_says_so(api, session, cellar, ocr):
    cid = snap(api, barcode="8006063000126")
    resp = api.post(
        f"/inbox/{cid}/process",
        data={"wine_id": str(cellar["produttori"]), "quantity": "", "price": "x"},
        headers=HTMX,
    )
    assert resp.status_code == 400 and resp.headers["HX-Retarget"] == "#flash"
    assert "How many bottles?" in text(resp) and "Enter a price" in text(resp)
    assert not gone(session, cid)


# --- photo whose label names another vintage: copy its details --------------------------------


def test_label_text_other_vintage_fills_the_form_from_it(api, session, cellar, ocr):
    ocr.result = LabelText("RIDGE\nMONTE BELLO\nSanta Cruz Mountains 2019", 2019)
    cid = snap(api, quantity=1)
    body = text(api.get(f"/inbox/{cid}"))
    assert "RIDGE\nMONTE BELLO" in body and "Vintage looks like <strong>2019</strong>" in body
    assert "same name, other vintage" in flat(body)
    assert f'href="/inbox/{cid}?like={cellar["ridge16"]}">Use its details</a>' in body
    assert match_button(body, cellar["ridge16"]) is None  # a different wine: no one-click
    assert 'name="vintage" id="f-vintage" value="2019"' in body  # the guess, to check

    body = text(api.get(f"/inbox/{cid}?like={cellar['ridge16']}"))
    assert "Its details are filled in below." in body
    assert 'name="producer" id="f-producer" value="Ridge"' in body
    assert 'name="wine_name" id="f-wine_name" value="Monte Bello"' in body
    assert 'name="region" id="f-region" value="Santa Cruz Mountains"' in body
    assert '<option value="red" selected>' in body
    assert 'value="Zinfandel"' in body and 'value="70"' in body
    assert 'name="vintage" id="f-vintage" value="2019"' in body  # the capture's, not 2016
    assert ocr.calls == 1  # read once, then cached

    form = {"producer": "Ridge", "wine_name": "Monte Bello", "vintage": "2019",
            "wine_type": "red", "country": "USA", "region": "Santa Cruz Mountains",
            "grape": ["Zinfandel"], "percentage": ["70"], "quantity": "1"}  # fmt: skip
    resp = api.post(f"/inbox/{cid}/process", data=form, headers=HTMX)
    assert resp.status_code == 204
    wine = session.query(Wine).filter_by(wine_name="Monte Bello", vintage=2019).one()
    assert [wv.varietal.name for wv in wine.varietals] == ["Zinfandel"]
    assert wine.label_photo_path and gone(session, cid)


def test_like_ignores_a_wine_that_isnt_a_match(api, cellar, ocr):
    cid = snap(api)
    body = text(api.get(f"/inbox/{cid}?like={cellar['ridge16']}"))
    assert 'name="producer" id="f-producer" value=""' in body


# --- typed during a stock count, no photo -----------------------------------------------------


def test_typed_capture_matches_and_joins_the_existing_wine(api, session, cellar, ocr):
    cid = typed(api, producer="ridge", vintage=2021, quantity=2,
                storage_unit_id=cellar["fridge"], rack_number="4")  # fmt: skip
    body = text(api.get(f"/inbox/{cid}"))
    assert "<h2>Captured</h2>" in body and "label-photo" not in body
    assert "4 on hand · same name" in flat(body) and match_button(body, cellar["ridge21"])
    assert 'name="rack_number" id="f-rack_number" value="4"' in body
    assert ocr.calls == 0  # nothing to read

    form = {"wine_id": str(cellar["ridge21"]), "quantity": "2",
            "storage_unit_id": str(cellar["fridge"]), "rack_number": "4"}  # fmt: skip
    assert api.post(f"/inbox/{cid}/process", data=form, headers=HTMX).status_code == 204
    new = lots_of(session, cellar["ridge21"])[-1]
    assert (new.quantity, new.rack_number) == (2, "4") and gone(session, cid)


def test_typed_capture_of_a_new_wine(api, session, cellar, ocr):
    cid = typed(api, producer="Wiemer", wine_name="Magdalena", vintage=2020, quantity=3)
    body = text(api.get(f"/inbox/{cid}"))
    assert "These may be" not in body and "This may be" not in body
    assert 'name="producer" id="f-producer" value="Wiemer"' in body
    assert 'name="quantity" id="f-quantity" value="3"' in body
    form = {"producer": "Wiemer", "wine_name": "Magdalena", "vintage": "2020",
            "wine_type": "white", "country": "USA", "quantity": "3"}  # fmt: skip
    assert api.post(f"/inbox/{cid}/process", data=form, headers=HTMX).status_code == 204
    wine = session.query(Wine).filter_by(producer="Wiemer").one()
    assert wine.label_photo_path is None and wine.lots[0].quantity == 3


# --- a photo nothing matches: the prefilled form ----------------------------------------------


def test_new_wine_from_a_photo(api, session, cellar, ocr, tmp_path):
    ocr.result = LabelText("CLOS ROUGEARD\nSAUMUR CHAMPIGNY\n2017", 2017)
    cid = snap(api, quantity=2, storage_unit_id=cellar["fridge"], rack_number="5",
               barcode="089819723393", note="Chambers St, $29")  # fmt: skip
    body = text(api.get(f"/inbox/{cid}"))
    assert "This may be" not in body and "These may be" not in body
    assert 'name="vintage" id="f-vintage" value="2017"' in body
    assert 'name="barcode" id="f-barcode" value="089819723393"' in body
    assert f'<option value="{cellar["fridge"]}" selected>SubZero</option>' in body
    assert "Note from the capture: <strong>Chambers St, $29</strong>" in body
    assert "/wines/new/similar" not in body  # the Inbox shows its own matches
    assert f'action="/inbox/{cid}/process"' in body and 'href="/inbox">Cancel' in body

    form = {"producer": "Clos Rougeard", "wine_name": "Saumur-Champigny", "vintage": "2017",
            "wine_type": "red", "country": "France", "region": "Loire",
            "grape": ["Cabernet Franc"], "percentage": [""], "barcode": "089819723393",
            "quantity": "2", "price": "29", "purchase_source": "Chambers St",
            "storage_unit_id": str(cellar["fridge"]), "rack_number": "5"}  # fmt: skip
    resp = api.post(f"/inbox/{cid}/process", data=form, headers=HTMX)
    assert resp.status_code == 204
    wine = session.query(Wine).filter_by(producer="Clos Rougeard").one()
    assert wine.barcode == "089819723393" and wine.label_photo_path
    [lot] = wine.lots
    assert (lot.quantity, lot.purchase_price_cents, lot.rack_number) == (2, 2900, "5")
    assert gone(session, cid)
    stored = sorted(p.name for p in photos.uploads_dir(tmp_path).iterdir())
    assert stored == [wine.label_photo_path.rsplit("/", 1)[-1]]  # moved, not copied


def test_bad_form_keeps_the_capture_and_the_input(api, session, cellar, ocr):
    cid = snap(api)
    form = {"producer": "Somebody", "wine_type": "red", "country": "", "quantity": "1"}
    resp = api.post(f"/inbox/{cid}/process", data=form, headers=HTMX)
    assert resp.status_code == 422
    body = text(resp)
    assert body.lstrip().startswith('<form id="wine-form"')
    assert "Enter the country." in body and 'value="Somebody"' in body
    assert (
        not gone(session, cid) and session.query(Wine).filter_by(producer="Somebody").count() == 0
    )


def test_model_error_rolls_back_new_grapes_too(api, session, cellar, ocr):
    cid = snap(api)
    form = {"producer": "Somebody", "wine_type": "red", "country": "USA", "vintage": "1066",
            "grape": ["Brand New Grape"], "percentage": [""], "quantity": "1"}  # fmt: skip
    resp = api.post(f"/inbox/{cid}/process", data=form, headers=HTMX)
    assert resp.status_code == 422 and "Must be between 1800 and" in text(resp)
    assert session.query(Varietal).filter_by(name="Brand New Grape").count() == 0
    assert not gone(session, cid)


def test_ocr_unavailable_says_so_and_tries_again_next_time(api, cellar, ocr):
    ocr.result = OCRUnavailable("tesseract missing")
    cid = snap(api)
    assert "The label couldn't be read" in text(api.get(f"/inbox/{cid}"))
    ocr.result = LabelText("RIDGE GEYSERVILLE 2021", 2021)
    body = text(api.get(f"/inbox/{cid}"))
    assert "RIDGE GEYSERVILLE 2021" in body and "4 on hand · same name" in flat(body)


# --- moving on, discarding --------------------------------------------------------------------


def test_processing_goes_on_to_the_next_capture(api, cellar, ocr):
    older = typed(api, producer="Wiemer")
    newer = typed(api, producer="Ridge", vintage=2021)
    form = {"wine_id": str(cellar["ridge21"]), "quantity": "1"}
    resp = api.post(f"/inbox/{newer}/process", data=form, headers=HTMX)
    assert resp.headers["HX-Redirect"] == f"/inbox/{older}"


def test_discard_removes_the_capture_and_its_photo(api, session, cellar, ocr, tmp_path):
    cid = snap(api)
    assert len(list(photos.uploads_dir(tmp_path).iterdir())) == 1
    resp = api.delete(f"/inbox/{cid}", headers=HTMX)
    assert resp.status_code == 204 and resp.headers["HX-Redirect"] == "/inbox"
    assert gone(session, cid) and list(photos.uploads_dir(tmp_path).iterdir()) == []
    assert "Capture discarded." in text(api.get("/inbox"))


def test_a_processed_capture_is_a_404(api, cellar, ocr):
    cid = typed(api, producer="Ridge", vintage=2021)
    api.post(f"/inbox/{cid}/process", data={"wine_id": str(cellar["ridge21"]), "quantity": "1"},
             headers=HTMX)  # fmt: skip
    assert api.get(f"/inbox/{cid}").status_code == 404
    resp = api.post(f"/inbox/{cid}/process", data={"wine_id": "1", "quantity": "1"}, headers=HTMX)
    assert resp.status_code == 404 and resp.headers["HX-Retarget"] == "#flash"


def test_processing_needs_the_htmx_header(api, session, cellar):
    cid = typed(api, producer="Ridge", vintage=2021)
    resp = api.post(
        f"/inbox/{cid}/process", data={"wine_id": str(cellar["ridge21"]), "quantity": "1"}
    )
    assert resp.status_code == 403 and not gone(session, cid)


def test_inbox_pages_need_login(client):
    for url in ["/inbox", "/inbox/1"]:
        assert client.get(url).status_code == 302


@pytest.mark.parametrize(
    ("gtin", "printed"),
    [("00089819723393", "089819723393"), ("08006063000126", "8006063000126"), (None, None)],
)
def test_printed_barcode(gtin, printed):
    assert printed_barcode(gtin) == printed


def test_label_match_prefills_producer_and_country(api, cellar, ocr):
    ocr.result = LabelText("RIDGE\nGEYSERVILLE\n2021", 2021)
    body = text(api.get(f"/inbox/{snap(api)}"))
    assert 'name="producer" id="f-producer" value="Ridge"' in body
    assert 'name="country" id="f-country" value="USA"' in body
    assert 'name="wine_name" id="f-wine_name" value=""' in body  # may be another cuvée


@pytest.fixture
def new_york(monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_capture_dates_are_local(api, session, cellar, new_york):
    # 01:30 UTC on 19 Nov is still the evening of 18 Nov in New York.
    cid = typed(api, producer="Wiemer")
    session.get(Capture, cid).captured_at = datetime(2026, 11, 19, 1, 30)
    session.commit()
    assert "18 Nov 2026" in text(api.get("/inbox"))
    body = text(api.get(f"/inbox/{cid}"))
    assert "<dd>18 Nov 2026</dd>" in body and 'value="2026-11-18"' in body


def test_typed_producer_gets_the_matched_wines_country(api, cellar, ocr):
    cid = typed(api, producer="ridge", vintage=2019)  # Ridge wines match, other vintages
    body = text(api.get(f"/inbox/{cid}"))
    assert 'name="producer" id="f-producer" value="ridge"' in body  # as typed
    assert 'name="country" id="f-country" value="USA"' in body


def test_no_match_no_country(api, cellar, ocr):
    body = text(api.get(f"/inbox/{typed(api, producer='Wiemer')}"))
    assert 'name="country" id="f-country" value=""' in body
