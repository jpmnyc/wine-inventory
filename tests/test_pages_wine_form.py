"""Add and edit wine, and add bottles (task 10.4)."""

import html
import io
import re
from datetime import date

import pytest
from PIL import Image

from wine.migrate import upgrade
from wine.models import BottleLot, StorageUnit, Varietal, Wine
from wine.pages.wine_form import parse_price

HTMX = {"HX-Request": "true", "X-Requested-With": "XMLHttpRequest"}
ADD = "/wines/new"


@pytest.fixture
def app(app):
    upgrade(app)
    return app


@pytest.fixture
def cellar(session):
    fridge = StorageUnit(name="SubZero")
    zin = Varietal(name="Zinfandel")
    ridge = Wine(
        country="France", producer="Ridge", wine_name="Geyserville", wine_type="red", vintage=2021
    )
    session.add_all([fridge, zin, ridge, Varietal(name="Grüner Veltliner")])
    session.flush()
    session.add(BottleLot(wine=ridge, quantity=2, storage_unit=fridge, rack_number="3"))
    session.commit()
    return {"fridge": fridge.id, "zin": zin.id, "ridge": ridge.id}


def text(resp):
    return html.unescape(resp.get_data(as_text=True))


def jpeg(size=(400, 300)):
    buf = io.BytesIO()
    Image.new("RGB", size, (120, 20, 40)).save(buf, "JPEG")
    return buf.getvalue()


def new_wine(**overrides):
    form = {
        "producer": "Kistler",
        "wine_name": "Les Noisetiers",
        "vintage": "2022",
        "wine_type": "white",
        "country": "USA",
        "region": "Sonoma Coast",
        "quantity": "3",
        "price": "$60",
        "purchase_date": "2026-11-01",
        "purchase_source": "Winery",
        "rack_number": "1",
    }
    form.update(overrides)
    return {k: v for k, v in form.items() if v is not None}


def wine_named(session, producer):
    session.expire_all()
    return session.query(Wine).filter_by(producer=producer).one_or_none()


# --- the form -----------------------------------------------------------------------------


def test_add_form(auth_client, cellar):
    body = text(auth_client.get(ADD))
    assert body.startswith("<!doctype html>") and "<title>Add wine · CruControl</title>" in body
    assert 'id="wine-form"' in body and 'hx-encoding="multipart/form-data"' in body
    assert f'value="{date.today().isoformat()}"' in body  # bought today, by default
    assert '<option value="Ridge">' in body  # producers already used are suggested
    assert '<option value="Grüner Veltliner">' in body
    assert 'name="photo"' in body and 'form="wine-form"' in body
    assert "wine_form.js" in body


def test_add_by_hand(auth_client, session, cellar):
    form = new_wine(storage_unit_id=str(cellar["fridge"]))
    form["grape"] = ["Chardonnay", "grüner veltliner"]  # a new grape and a known one
    form["percentage"] = ["90", "10"]
    resp = auth_client.post(ADD, data=form, headers=HTMX)
    assert resp.status_code == 204, text(resp)[:400]
    wine = wine_named(session, "Kistler")
    assert resp.headers["HX-Redirect"] == f"/wines/{wine.id}"
    assert (wine.vintage, wine.wine_type.value, wine.volume_ml) == (2022, "white", 750)
    assert [(wv.varietal.name, wv.percentage) for wv in wine.varietals] == [
        ("Chardonnay", 90.0),
        ("Grüner Veltliner", 10.0),  # matched, not duplicated
    ]
    assert session.query(Varietal).count() == 3
    [lot] = wine.lots
    assert (lot.quantity, lot.purchase_price_cents, lot.purchase_source) == (3, 6000, "Winery")
    assert (lot.storage_unit_id, lot.rack_number, lot.purchase_date) == (
        cellar["fridge"],
        "1",
        date(2026, 11, 1),
    )
    page = text(auth_client.get(resp.headers["HX-Redirect"]))
    assert "Added Kistler with 3 bottles." in page  # flashed onto the wine's page


def test_next_form_remembers_the_location(auth_client, cellar):
    auth_client.post(ADD, data=new_wine(storage_unit_id=str(cellar["fridge"])), headers=HTMX)
    body = text(auth_client.get(ADD))
    assert f'<option value="{cellar["fridge"]}" selected>SubZero</option>' in body
    assert 'name="rack_number" id="f-rack_number" value="1"' in body


@pytest.mark.parametrize(
    ("overrides", "field", "message"),
    [
        ({"producer": ""}, "producer", "Enter the producer."),
        ({"wine_type": ""}, "wine_type", "Choose a type."),
        ({"country": " "}, "country", "Enter the country."),
        ({"vintage": "twenty"}, "vintage", "Enter a whole number."),
        ({"price": "cheap"}, "price", "Enter a price like 45 or 45.50."),
        ({"quantity": ""}, "quantity", "How many bottles?"),
        ({"quantity": "0"}, "quantity", "Must be at least 1 for a new lot."),
        ({"vintage": "1066"}, "vintage", "Must be between 1800 and"),  # the models' rules
        ({"barcode": "12ab"}, "barcode", "Must contain digits only."),
    ],
)
def test_bad_input_rerenders_the_form(auth_client, session, cellar, overrides, field, message):
    resp = auth_client.post(ADD, data=new_wine(**overrides), headers=HTMX)
    assert resp.status_code == 422
    body = text(resp)
    assert body.lstrip().startswith('<form id="wine-form"')
    error = re.search(rf'<small class="error" id="e-{field}">([^<]*)</small>', body)
    assert error and message in error.group(1)
    assert 'value="Les Noisetiers"' in body  # what was typed is kept
    assert wine_named(session, "Kistler") is None


def test_several_problems_reported_together(auth_client, cellar):
    body = text(auth_client.post(ADD, data=new_wine(producer="", price="x"), headers=HTMX))
    assert "Enter the producer." in body and "Enter a price like 45 or 45.50." in body


# --- duplicates ------------------------------------------------------------------------------


def test_same_producer_and_vintage_offers_the_existing_wine(auth_client, session, cellar):
    form = new_wine(producer="RIDGE", wine_name="", vintage="2021", wine_type="red")
    resp = auth_client.post(ADD, data=form, headers=HTMX)
    assert resp.status_code == 409
    body = text(resp)
    assert "You already have this wine" in body
    assert f"/wines/{cellar['ridge']}/lots" in body and "Add the bottles to this wine" in body
    assert session.query(Wine).count() == 1

    resp = auth_client.post(ADD, data={**form, "confirm_new": "1"}, headers=HTMX)
    assert resp.status_code == 204
    assert session.query(Wine).count() == 2


def test_live_similar_hint(auth_client, cellar):
    hint = text(auth_client.get("/wines/new/similar?producer=ridge&vintage=2021", headers=HTMX))
    assert "Already in the cellar" in hint and "Geyserville" in hint and "2 on hand" in hint
    assert text(auth_client.get("/wines/new/similar?producer=ridge&vintage=2019")).strip() == ""
    assert text(auth_client.get("/wines/new/similar?producer=&vintage=2021")).strip() == ""


def test_add_the_bottles_to_the_existing_wine_instead(auth_client, session, cellar):
    form = {
        "quantity": "4",
        "price": "45",
        "storage_unit_id": "",
        "rack_number": "",
        "from_add_form": "1",
    }
    resp = auth_client.post(f"/wines/{cellar['ridge']}/lots", data=form, headers=HTMX)
    assert resp.status_code == 204
    assert resp.headers["HX-Redirect"] == f"/wines/{cellar['ridge']}"
    session.expire_all()
    assert sorted(lot.quantity for lot in session.get(Wine, cellar["ridge"]).lots) == [2, 4]

    bad = auth_client.post(
        f"/wines/{cellar['ridge']}/lots", data={**form, "quantity": "x"}, headers=HTMX
    )
    assert bad.status_code == 400 and bad.headers["HX-Retarget"] == "#flash"


# --- photo and barcode ----------------------------------------------------------------------------


def test_add_with_a_label_photo(auth_client, session, cellar):
    data = new_wine()
    data["photo"] = (io.BytesIO(jpeg()), "label.jpg")
    resp = auth_client.post(ADD, data=data, headers=HTMX, content_type="multipart/form-data")
    assert resp.status_code == 204
    wine = wine_named(session, "Kistler")
    assert wine.label_photo_path
    page = text(auth_client.get(f"/wines/{wine.id}"))
    assert 'class="label-photo"' in page


def test_unreadable_photo_still_saves_the_wine(auth_client, session, cellar):
    data = new_wine()
    data["photo"] = (io.BytesIO(b"not an image"), "label.jpg")
    resp = auth_client.post(ADD, data=data, headers=HTMX, content_type="multipart/form-data")
    assert resp.status_code == 204
    wine = wine_named(session, "Kistler")
    assert wine is not None and wine.label_photo_path is None
    assert "Saved, but the label photo wasn't" in text(auth_client.get(f"/wines/{wine.id}"))


def test_add_with_a_barcode(auth_client, session, cellar):
    # The page looks the code up through the JSON API (tests/test_barcode.py);
    # the form then saves it with the wine.
    resp = auth_client.post(ADD, data=new_wine(barcode="089819723393"), headers=HTMX)
    assert resp.status_code == 204
    assert wine_named(session, "Kistler").barcode == "089819723393"


# --- edit ---------------------------------------------------------------------------------------


def test_edit_form_is_prefilled(auth_client, session, cellar):
    ridge = session.get(Wine, cellar["ridge"])
    from wine.models import WineVarietal

    ridge.varietals = [WineVarietal(varietal_id=cellar["zin"], percentage=80, position=0)]
    session.commit()
    body = text(auth_client.get(f"/wines/{cellar['ridge']}/edit"))
    assert "<title>Edit wine · CruControl</title>" in body
    assert 'name="producer" id="f-producer" value="Ridge"' in body
    assert '<option value="red" selected>Red</option>' in body
    assert 'value="Zinfandel"' in body and 'value="80"' in body
    assert 'name="quantity"' not in body  # bottles are added separately
    assert "similar_wines" not in body and "/wines/new/similar" not in body


def test_edit_saves_and_replaces_the_blend(auth_client, session, cellar):
    form = {
        "producer": "Ridge",
        "wine_name": "Lytton Springs",
        "vintage": "",
        "wine_type": "red",
        "country": "USA",
        "drink_to_year": "2035",
        "grape": ["Petite Sirah"],
        "percentage": [""],
    }
    resp = auth_client.post(f"/wines/{cellar['ridge']}/edit", data=form, headers=HTMX)
    assert resp.status_code == 204
    assert resp.headers["HX-Redirect"] == f"/wines/{cellar['ridge']}"
    session.expire_all()
    ridge = session.get(Wine, cellar["ridge"])
    assert (ridge.wine_name, ridge.vintage, ridge.drink_to_year) == ("Lytton Springs", None, 2035)
    assert [wv.varietal.name for wv in ridge.varietals] == ["Petite Sirah"]
    assert "Saved." in text(auth_client.get(f"/wines/{cellar['ridge']}"))


def test_edit_errors_rerender(auth_client, cellar):
    resp = auth_client.post(
        f"/wines/{cellar['ridge']}/edit", data={"producer": "", "wine_type": "red"}, headers=HTMX
    )
    assert resp.status_code == 422 and "Enter the producer." in text(resp)


def test_edit_replaces_and_removes_the_photo(auth_client, session, cellar):
    url = f"/wines/{cellar['ridge']}/edit"
    base = {"producer": "Ridge", "wine_type": "red", "country": "USA"}
    auth_client.post(
        url,
        data={**base, "photo": (io.BytesIO(jpeg()), "a.jpg")},
        headers=HTMX,
        content_type="multipart/form-data",
    )
    session.expire_all()
    assert session.get(Wine, cellar["ridge"]).label_photo_path
    assert "Remove the label photo" in text(auth_client.get(url))

    auth_client.post(url, data={**base, "remove_photo": "1"}, headers=HTMX)
    session.expire_all()
    assert session.get(Wine, cellar["ridge"]).label_photo_path is None


# --- add bottles from the wine's page -------------------------------------------------------------


def test_add_bottles_inline_rerenders_the_wine(auth_client, session, cellar):
    form_html = text(auth_client.get(f"/wines/{cellar['ridge']}/lots/new", headers=HTMX))
    assert form_html.lstrip().startswith('<form id="add-bottles-form"')
    resp = auth_client.post(
        f"/wines/{cellar['ridge']}/lots",
        data={"quantity": "6", "price": "45.50", "storage_unit_id": str(cellar["fridge"])},
        headers={**HTMX, "HX-Target": "add-bottles-form"},
    )
    assert resp.status_code == 200
    assert resp.headers["HX-Retarget"] == "#wine" and resp.headers["HX-Trigger"] == "cellar-changed"
    body = text(resp)
    assert body.lstrip().startswith('<article id="wine"')
    assert "Added 6 bottles." in body and "8 bottles" in body
    session.expire_all()
    new = max(session.get(Wine, cellar["ridge"]).lots, key=lambda lot: lot.id)
    assert (new.quantity, new.purchase_price_cents) == (6, 4550)


def test_add_bottles_errors_rerender_the_lot_form(auth_client, cellar):
    resp = auth_client.post(
        f"/wines/{cellar['ridge']}/lots",
        data={"quantity": "", "price": "abc"},
        headers={**HTMX, "HX-Target": "add-bottles-form"},
    )
    assert resp.status_code == 422
    body = text(resp)
    assert body.lstrip().startswith('<form id="add-bottles-form"')
    assert "How many bottles?" in body and "Enter a price" in body


def test_add_bottles_page_without_htmx_header_is_refused(auth_client, cellar):
    resp = auth_client.post(f"/wines/{cellar['ridge']}/lots", data={"quantity": "1"})
    assert resp.status_code == 403


def test_wine_page_offers_add_bottles_and_edit(auth_client, cellar):
    body = text(auth_client.get(f"/wines/{cellar['ridge']}"))
    assert f'hx-get="/wines/{cellar["ridge"]}/lots/new"' in body
    assert f'href="/wines/{cellar["ridge"]}/edit"' in body


# --- edit a lot ----------------------------------------------------------------------------------


def _lot(session, wine_id):
    session.expire_all()
    return session.get(Wine, wine_id).lots[0]


def test_wine_page_offers_edit_per_lot(auth_client, session, cellar):
    lot = _lot(session, cellar["ridge"])
    body = text(auth_client.get(f"/wines/{cellar['ridge']}"))
    assert f'hx-get="/wines/{cellar["ridge"]}/lots/{lot.id}/edit"' in body


def test_edit_lot_form_is_prefilled(auth_client, session, cellar):
    lot = _lot(session, cellar["ridge"])
    lot.purchase_price_cents, lot.purchase_date = 4505, date(2026, 1, 2)
    session.commit()
    body = text(auth_client.get(f"/wines/{cellar['ridge']}/lots/{lot.id}/edit", headers=HTMX))
    assert body.lstrip().startswith('<form id="edit-lot-form"')
    assert 'name="quantity" id="f-quantity" value="2"' in body and 'min="0"' in body
    assert f'<option value="{cellar["fridge"]}" selected>' in body
    assert 'value="3"' in body and 'value="45.05"' in body and 'value="2026-01-02"' in body


def test_edit_lot_moves_it_and_rerenders_the_wine(auth_client, session, cellar):
    lot = _lot(session, cellar["ridge"])
    resp = auth_client.post(
        f"/wines/{cellar['ridge']}/lots/{lot.id}/edit",
        data={"quantity": "2", "storage_unit_id": "", "rack_number": ""},
        headers={**HTMX, "HX-Target": "edit-lot-form"},
    )
    assert resp.status_code == 200
    assert resp.headers["HX-Retarget"] == "#wine" and resp.headers["HX-Trigger"] == "cellar-changed"
    assert "Saved." in text(resp)
    lot = _lot(session, cellar["ridge"])
    assert (lot.storage_unit_id, lot.rack_number) == (None, None)

    auth_client.post(
        f"/wines/{cellar['ridge']}/lots/{lot.id}/edit",
        data={"quantity": "0", "storage_unit_id": str(cellar["fridge"]), "rack_number": "B2"},
        headers={**HTMX, "HX-Target": "edit-lot-form"},
    )
    lot = _lot(session, cellar["ridge"])
    assert (lot.quantity, lot.storage_unit_id, lot.rack_number) == (0, cellar["fridge"], "B2")


def test_edit_lot_errors_rerender_the_form(auth_client, session, cellar):
    lot = _lot(session, cellar["ridge"])
    resp = auth_client.post(
        f"/wines/{cellar['ridge']}/lots/{lot.id}/edit",
        data={"quantity": "-1", "price": "abc"},
        headers={**HTMX, "HX-Target": "edit-lot-form"},
    )
    assert resp.status_code == 422
    body = text(resp)
    assert body.lstrip().startswith('<form id="edit-lot-form"') and "Enter a price" in body
    assert _lot(session, cellar["ridge"]).quantity == 2


def test_edit_lot_of_another_wine_is_not_found(auth_client, session, cellar):
    lot = _lot(session, cellar["ridge"])
    other = Wine(country="Italy", producer="Other", wine_type="red")
    session.add(other)
    session.commit()
    assert auth_client.get(f"/wines/{other.id}/lots/{lot.id}/edit", headers=HTMX).status_code == 404


@pytest.mark.parametrize(
    ("raw", "cents"),
    [("45", 4500), ("$45.50", 4550), ("1,200", 120000), (" 9.9 ", 990), ("", None), ("0", 0)],
)
def test_parse_price(raw, cents):
    assert parse_price(raw) == cents


@pytest.mark.parametrize("raw", ["abc", "-5", "4.999", "$"])
def test_parse_price_rejects(raw):
    with pytest.raises(ValueError):
        parse_price(raw)


def test_every_new_route_needs_login(client, cellar):
    for url in [ADD, f"/wines/{cellar['ridge']}/edit", f"/wines/{cellar['ridge']}/lots/new"]:
        resp = client.get(url)
        assert resp.status_code == 302 and re.match(r"/login", resp.headers["Location"])


def test_region_suggestions_follow_the_country(auth_client, session, cellar):
    session.add_all(
        [
            Wine(producer="Ridge", wine_type="red", country="USA", region="Sonoma County"),
            Wine(producer="Jaboulet", wine_type="red", country="France", region="Rhône"),
            Wine(producer="Chave", wine_type="red", country="france", region="Rhône"),
        ]
    )
    session.commit()

    def regions(body):
        datalist = re.search(r'<datalist id="dl-regions">(.*?)</datalist>', body).group(1)
        return re.findall(r'<option value="([^"]*)">', datalist)

    add_form = text(auth_client.get(ADD))
    assert regions(add_form) == []  # no country yet, so no region either
    assert re.search(r'name="region"[^>]* disabled placeholder="Enter the country first"', add_form)
    data = re.search(
        r'<script type="application/json" id="regions-data">(.*?)</script>',
        text(auth_client.get(ADD)),
    )
    assert '"usa": ["Sonoma County"]' in data.group(1) and '"france": ["Rhône"]' in data.group(1)

    session.get(Wine, cellar["ridge"]).country = "usa"
    session.commit()
    page = text(auth_client.get(f"/wines/{cellar['ridge']}/edit"))
    assert regions(page) == ["Sonoma County"]
    assert not re.search(r'name="region"[^>]* disabled', page)
    session.get(Wine, cellar["ridge"]).country = "Chile"
    session.commit()
    assert regions(text(auth_client.get(f"/wines/{cellar['ridge']}/edit"))) == []


def test_wine_name_suggestions_follow_the_producer(auth_client, session, cellar):
    session.add_all(
        [
            Wine(producer="Ridge", wine_name="Monte Bello", wine_type="red", country="USA"),
            Wine(producer="ridge", wine_name="Lytton Springs", wine_type="red", country="USA"),
            Wine(producer="Ridge", wine_name="Monte Bello", wine_type="red", country="USA"),
            Wine(producer="Kistler", wine_name="Les Noisetiers", wine_type="white", country="USA"),
        ]
    )
    session.commit()

    def names(body):
        datalist = re.search(r'<datalist id="dl-names">(.*?)</datalist>', body).group(1)
        return re.findall(r'<option value="([^"]*)">', datalist)

    assert names(text(auth_client.get(ADD))) == []  # no producer typed yet
    data = re.search(
        r'<script type="application/json" id="names-data">(.*?)</script>',
        text(auth_client.get(ADD)),
    ).group(1)
    assert '"ridge": ["Geyserville", "Lytton Springs", "Monte Bello"]' in data
    edit = text(auth_client.get(f"/wines/{cellar['ridge']}/edit"))
    assert names(edit) == ["Geyserville", "Lytton Springs", "Monte Bello"]


def test_suggested_fields_are_drop_downs(auth_client, cellar):
    body = text(auth_client.get(ADD))
    for name, source in [
        ("producer", "dl-producers"),
        ("wine_name", "dl-names"),
        ("country", "dl-countries"),
        ("region", "dl-regions"),
        ("purchase_source", "dl-sources"),
    ]:
        assert re.search(rf'name="{name}"[^>]* data-combo="{source}" autocomplete="off"', body)
    assert 'name="grape" data-combo="dl-varietals"' in body
    assert ' list="dl-' not in body  # not the browser's own suggestions
    lot_form = text(auth_client.get(f"/wines/{cellar['ridge']}/lots/new", headers=HTMX))
    assert 'data-combo="dl-sources"' in lot_form and '<datalist id="dl-sources">' in lot_form


def test_edit_changes_the_type(auth_client, session, cellar):
    """A wine entered as red by mistake can be made white."""
    form = {
        "producer": "Ridge",
        "wine_name": "Geyserville",
        "vintage": "2021",
        "wine_type": "white",
        "country": "USA",
    }
    resp = auth_client.post(f"/wines/{cellar['ridge']}/edit", data=form, headers=HTMX)
    assert resp.status_code == 204
    session.expire_all()
    assert session.get(Wine, cellar["ridge"]).wine_type.value == "white"
    body = text(auth_client.get(f"/wines/{cellar['ridge']}"))
    assert "White" in body
