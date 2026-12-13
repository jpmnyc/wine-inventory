"""Wine detail (task 10.3): the page, the side panel, Opened one + Undo, tastings."""

import html
import re
from datetime import date, timedelta

import pytest

from wine.migrate import upgrade
from wine.models import BottleLot, StorageUnit, TastingEvent, Varietal, Wine, WineVarietal

HTMX = {"HX-Request": "true", "X-Requested-With": "XMLHttpRequest"}
PANEL = {**HTMX, "HX-Target": "panel"}


@pytest.fixture
def app(app):
    upgrade(app)
    return app


@pytest.fixture
def ridge(session):
    fridge = StorageUnit(name="SubZero")
    zin = Varietal(name="Zinfandel")
    wine = Wine(
        producer="Ridge",
        wine_name="Geyserville",
        wine_type="red",
        vintage=2021,
        country="USA",
        region="Sonoma County",
        abv=14.5,
        drink_from_year=2024,
        drink_to_year=2035,
    )
    other = Wine(country="France", producer="Vajra", wine_type="red")
    session.add_all([fridge, zin, wine, other])
    session.flush()
    session.add(WineVarietal(wine=wine, varietal=zin))
    fridge_lot = BottleLot(
        wine=wine,
        quantity=2,
        storage_unit=fridge,
        rack_number="3",
        purchase_price_cents=4500,
        purchase_source="K&L",
        unaccounted_qty=1,
        unaccounted_since=date(2026, 10, 2),
    )
    loose = BottleLot(wine=wine, quantity=1)
    empty = BottleLot(wine=wine, quantity=0, storage_unit=fridge, rack_number="9")
    other_lot = BottleLot(wine=other, quantity=1)
    session.add_all([fridge_lot, loose, empty, other_lot])
    session.flush()
    session.add_all(
        [
            TastingEvent(
                wine=wine,
                bottle_lot_id=fridge_lot.id,
                date=date(2026, 9, 1),
                rating=4.5,
                notes="Brambly.",
            ),  # fmt: skip
            TastingEvent(wine=wine, date=None, notes="At a restaurant."),
        ]
    )
    session.commit()
    return {
        "id": wine.id,
        "fridge_lot": fridge_lot.id,
        "loose": loose.id,
        "empty": empty.id,
        "other_lot": other_lot.id,
        "other_wine": other.id,
    }


def text(resp):
    return html.unescape(resp.get_data(as_text=True))


def lot_qty(session, lot_id):
    session.expire_all()
    return session.get(BottleLot, lot_id).quantity


def tastings(session, wine_id):
    session.expire_all()
    return session.query(TastingEvent).filter_by(wine_id=wine_id).order_by(TastingEvent.id).all()


# --- showing a wine ---------------------------------------------------------------------


def test_wine_page(auth_client, ridge):
    resp = auth_client.get(f"/wines/{ridge['id']}")
    assert resp.status_code == 200
    body = text(resp)
    assert body.startswith("<!doctype html>")
    assert "<title>Ridge Geyserville 2021 · CruControl</title>" in body
    assert 'class="producer">Ridge</span> Geyserville 2021</h1>' in body
    assert "Red · Sonoma County · USA" in re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", body))
    assert "3 bottles" in body and "1 not found yet" in body
    assert "1 not found in a stock count since 2 Oct 2026" in body
    assert "$45 each · K&L" in body
    assert "<dt>Grapes</dt><dd>Zinfandel</dd>" in body and "<dt>ABV</dt><dd>14.5%</dd>" in body
    assert f'id="lot-{ridge["empty"]}"' not in body  # empty lots aren't listed
    assert "★★★★½" in body and "Brambly." in body
    assert "Date unknown" in body and "At a restaurant." in body
    assert "Open as a page" not in body


def test_side_panel_is_the_fragment(auth_client, ridge):
    body = text(auth_client.get(f"/wines/{ridge['id']}", headers=PANEL))
    assert body.lstrip().startswith('<article id="wine"') and "<html" not in body
    assert "Open as a page" in body and "data-close-panel" in body


def test_actions_in_the_panel_stay_panel_shaped(auth_client, ridge):
    resp = auth_client.post(
        f"/wines/{ridge['id']}/lots/{ridge['loose']}/opened", headers={**HTMX, "X-Panel": "1"}
    )
    body = text(resp)
    assert "Open as a page" in body and """hx-headers='{"X-Panel": "1"}'""" in body


def test_cellar_has_a_panel_and_refreshes_on_change(auth_client, ridge):
    body = text(auth_client.get("/wines?type=red"))
    assert '<aside id="panel" class="panel" aria-label="Wine" hidden></aside>' in body
    assert 'hx-get="/wines?type=red" hx-trigger="cellar-changed from:body"' in body


def test_unknown_wine_is_a_404_page(auth_client, ridge):
    resp = auth_client.get("/wines/999")
    assert resp.status_code == 404 and resp.mimetype == "text/html"


# --- Opened one and Undo ----------------------------------------------------------------------


def test_opened_one_updates_counts_without_a_reload(auth_client, session, ridge):
    url = f"/wines/{ridge['id']}/lots/{ridge['fridge_lot']}/opened"
    resp = auth_client.post(url, headers=HTMX)
    assert resp.status_code == 200
    assert resp.headers["HX-Trigger"] == "cellar-changed"  # the table behind the panel too
    body = text(resp)
    assert body.lstrip().startswith('<article id="wine"')  # just the wine, swapped in place
    assert "2 bottles" in body and "Opened one, logged for today." in body
    assert "Open as a page" not in body  # opened from the page, not the panel
    assert lot_qty(session, ridge["fridge_lot"]) == 1

    new = tastings(session, ridge["id"])[-1]
    assert (new.date, new.bottle_lot_id) == (date.today(), ridge["fridge_lot"])
    assert f"/tastings/{new.id}?undo=1" in body


def test_undo_puts_the_bottle_back(auth_client, session, ridge):
    auth_client.post(f"/wines/{ridge['id']}/lots/{ridge['loose']}/opened", headers=HTMX)
    new = tastings(session, ridge["id"])[-1]
    resp = auth_client.delete(f"/wines/{ridge['id']}/tastings/{new.id}?undo=1", headers=HTMX)
    assert resp.status_code == 200 and resp.headers["HX-Trigger"] == "cellar-changed"
    body = text(resp)
    assert "Undone: the bottle is back in its lot." in body and "3 bottles" in body
    assert lot_qty(session, ridge["loose"]) == 1
    assert len(tastings(session, ridge["id"])) == 2


def test_opened_one_needs_htmx_header(auth_client, session, ridge):
    resp = auth_client.post(f"/wines/{ridge['id']}/lots/{ridge['loose']}/opened")
    assert resp.status_code == 403
    assert lot_qty(session, ridge["loose"]) == 1


def test_opened_one_from_an_empty_lot_shows_a_message(auth_client, ridge):
    resp = auth_client.post(f"/wines/{ridge['id']}/lots/{ridge['empty']}/opened", headers=HTMX)
    assert resp.status_code == 409
    assert resp.headers["HX-Retarget"] == "#flash"
    assert "That lot has no bottles left." in text(resp)


def test_opened_one_from_another_wines_lot_is_refused(auth_client, session, ridge):
    url = f"/wines/{ridge['id']}/lots/{ridge['other_lot']}/opened"
    assert auth_client.post(url, headers=HTMX).status_code == 400
    assert lot_qty(session, ridge["other_lot"]) == 1


def test_opened_button_disabled_on_empty_lot(auth_client, session, ridge):
    session.get(BottleLot, ridge["loose"]).quantity = 0
    session.get(BottleLot, ridge["loose"]).unaccounted_qty = 1  # still listed: one not found
    session.commit()
    body = text(auth_client.get(f"/wines/{ridge['id']}"))
    button = re.search(
        rf'<button[^>]*/lots/{ridge["loose"]}/opened"[^>]*>', body.replace("\n", " ")
    ).group(0)
    assert "disabled" in button
    other = re.search(
        rf'<button[^>]*/lots/{ridge["fridge_lot"]}/opened"[^>]*>', body.replace("\n", " ")
    ).group(0)
    assert "disabled" not in other


# --- deleting and editing tastings ------------------------------------------------------------


def test_delete_tasting_returns_its_bottle(auth_client, session, ridge):
    t = tastings(session, ridge["id"])[0]
    resp = auth_client.delete(f"/wines/{ridge['id']}/tastings/{t.id}", headers=HTMX)
    assert resp.status_code == 200
    assert "Tasting deleted; its bottle is back in its lot." in text(resp)
    assert lot_qty(session, ridge["fridge_lot"]) == 3


def test_delete_tasting_without_a_lot(auth_client, session, ridge):
    t = tastings(session, ridge["id"])[1]
    resp = auth_client.delete(f"/wines/{ridge['id']}/tastings/{t.id}", headers=HTMX)
    assert "Tasting deleted." in text(resp)


def test_edit_form_and_cancel(auth_client, session, ridge):
    t = tastings(session, ridge["id"])[0]
    form = text(auth_client.get(f"/wines/{ridge['id']}/tastings/{t.id}/edit", headers=HTMX))
    assert form.lstrip().startswith(f'<li class="tasting editing" id="tasting-{t.id}">')
    assert 'value="2026-09-01"' in form and '<option value="4.5" selected>' in form
    assert "Brambly.</textarea>" in form

    row = text(auth_client.get(f"/wines/{ridge['id']}/tastings/{t.id}", headers=HTMX))
    assert row.lstrip().startswith(f'<li class="tasting" id="tasting-{t.id}">')
    assert "from SubZero · 3" in row


def test_save_tasting_edits(auth_client, session, ridge):
    t = tastings(session, ridge["id"])[0]
    resp = auth_client.put(
        f"/wines/{ridge['id']}/tastings/{t.id}",
        data={"date": "", "rating": "3", "notes": "Better a year on."},
        headers=HTMX,
    )
    assert resp.status_code == 200
    body = text(resp)
    assert "Date unknown" in body and "★★★" in body and "Better a year on." in body
    saved = tastings(session, ridge["id"])[0]
    assert (saved.date, saved.rating, saved.notes) == (None, 3.0, "Better a year on.")


def test_bad_tasting_edit_rerenders_the_form(auth_client, session, ridge):
    t = tastings(session, ridge["id"])[0]
    future = (date.today() + timedelta(days=5)).isoformat()
    resp = auth_client.put(
        f"/wines/{ridge['id']}/tastings/{t.id}",
        data={"date": future, "rating": "4", "notes": "typed this"},
        headers=HTMX,
    )
    assert resp.status_code == 422
    body = text(resp)
    assert "can't be in the future" in body
    assert f'value="{future}"' in body and "typed this</textarea>" in body  # input kept
    assert tastings(session, ridge["id"])[0].rating == 4.5  # nothing saved


def test_tasting_must_belong_to_the_wine(auth_client, session, ridge):
    t = tastings(session, ridge["id"])[0]
    url = f"/wines/{ridge['other_wine']}/tastings/{t.id}"
    assert auth_client.get(url + "/edit", headers=HTMX).status_code == 404
    assert auth_client.delete(url, headers=HTMX).status_code == 404
    assert len(tastings(session, ridge["id"])) == 2


# --- flag for follow-up ------------------------------------------------------------------


def test_flag_for_follow_up_and_clear(auth_client, session, ridge):
    url = f"/wines/{ridge['id']}/follow-up"
    assert "Flag for follow-up" in text(auth_client.get(f"/wines/{ridge['id']}"))

    resp = auth_client.post(url, data={"flag": "1"}, headers=HTMX)
    assert resp.status_code == 200 and resp.headers["HX-Trigger"] == "cellar-changed"
    body = text(resp)
    assert "Flagged for follow-up." in body and 'value="0">Clear' in body
    session.expire_all()
    first = session.get(Wine, ridge["id"]).follow_up_at
    assert first is not None

    auth_client.post(url, data={"flag": "1"}, headers=HTMX)  # flagging again keeps the date
    session.expire_all()
    assert session.get(Wine, ridge["id"]).follow_up_at == first

    body = text(auth_client.post(url, data={"flag": "0"}, headers=HTMX))
    assert "Follow-up flag cleared." in body and "Flag for follow-up" in body
    session.expire_all()
    assert session.get(Wine, ridge["id"]).follow_up_at is None


def test_flag_from_the_phone_goes_back_to_the_phone_page(auth_client, session, ridge):
    resp = auth_client.post(
        f"/wines/{ridge['id']}/follow-up", data={"flag": "1", "back": "phone"}, headers=HTMX
    )
    assert resp.status_code == 204
    assert resp.headers["HX-Redirect"] == f"/opened/{ridge['id']}"
    assert "Flagged for follow-up" in text(auth_client.get(f"/opened/{ridge['id']}"))


def test_flag_needs_htmx_header(auth_client, ridge):
    resp = auth_client.post(f"/wines/{ridge['id']}/follow-up", data={"flag": "1"})
    assert resp.status_code == 403


def test_flag_shows_in_the_api(auth_client, session, ridge):
    assert auth_client.get(f"/api/v1/wines/{ridge['id']}").get_json()["follow_up_at"] is None
    auth_client.post(f"/wines/{ridge['id']}/follow-up", data={"flag": "1"}, headers=HTMX)
    assert auth_client.get(f"/api/v1/wines/{ridge['id']}").get_json()["follow_up_at"].endswith("Z")


# --- Move one -----------------------------------------------------------------------------------


def lots_of(session, wine_id):
    session.expire_all()
    return sorted(session.get(Wine, wine_id).lots, key=lambda lot: lot.id)


def test_wine_page_offers_move_and_open_per_lot(auth_client, ridge):
    body = text(auth_client.get(f"/wines/{ridge['id']}"))
    assert f'hx-get="/wines/{ridge["id"]}/lots/{ridge["fridge_lot"]}/move"' in body
    assert ">Move one</button>" in body and ">Open one</button>" in body
    assert ">Opened one<" not in body


def test_move_form_is_inline(auth_client, ridge):
    url = f"/wines/{ridge['id']}/lots/{ridge['fridge_lot']}/move"
    body = text(auth_client.get(url, headers=HTMX))
    assert body.lstrip().startswith('<form id="move-lot-form"')
    assert "From <strong>SubZero</strong> · rack 3 to:" in body
    assert 'max="2"' in body


def test_move_one_splits_the_lot_keeping_purchase_details(auth_client, session, ridge):
    url = f"/wines/{ridge['id']}/lots/{ridge['fridge_lot']}/move"
    resp = auth_client.post(
        url,
        data={"storage_unit_id": "", "rack_number": "7", "quantity": "1"},
        headers={**HTMX, "HX-Target": "move-lot-form"},
    )
    assert resp.status_code == 200
    assert resp.headers["HX-Trigger"] == "cellar-changed"
    assert resp.headers["HX-Retarget"] == "#wine"
    assert "Moved one bottle to no location, rack 7." in text(resp)
    fridge, *_, new = lots_of(session, ridge["id"])
    assert (fridge.quantity, fridge.unaccounted_qty) == (1, 1)  # not-found stays put
    assert (new.quantity, new.storage_unit_id, new.rack_number) == (1, None, "7")
    assert (new.purchase_price_cents, new.purchase_source) == (4500, "K&L")


def test_moving_all_bottles_moves_the_lot(auth_client, session, ridge):
    before = len(lots_of(session, ridge["id"]))
    fridge = session.get(BottleLot, ridge["fridge_lot"])
    url = f"/wines/{ridge['id']}/lots/{ridge['loose']}/move"
    auth_client.post(
        url,
        data={"storage_unit_id": str(fridge.storage_unit_id), "rack_number": "1", "quantity": "1"},
        headers={**HTMX, "HX-Target": "move-lot-form"},
    )
    loose = session.get(BottleLot, ridge["loose"])
    assert len(lots_of(session, ridge["id"])) == before
    assert (loose.quantity, loose.rack_number) == (1, "1")


def test_moving_joins_a_matching_lot_there(auth_client, session, ridge):
    url = f"/wines/{ridge['id']}/lots/{ridge['fridge_lot']}/move"
    form = {"storage_unit_id": "", "rack_number": "7", "quantity": "1"}
    headers = {**HTMX, "HX-Target": "move-lot-form"}
    auth_client.post(url, data=form, headers=headers)
    before = len(lots_of(session, ridge["id"]))
    session.get(BottleLot, ridge["fridge_lot"]).quantity = 2
    session.commit()
    auth_client.post(url, data=form, headers=headers)
    lots = lots_of(session, ridge["id"])
    assert len(lots) == before and lots[-1].quantity == 2


@pytest.mark.parametrize(
    ("form", "message"),
    [
        ({"rack_number": "3", "quantity": "1"}, "Is where these bottles already are."),
        ({"rack_number": "7", "quantity": "3"}, "Must be between 1 and 2."),
    ],
)
def test_move_errors_rerender_the_form(auth_client, session, ridge, form, message):
    fridge = session.get(BottleLot, ridge["fridge_lot"])
    form = {**form, "storage_unit_id": str(fridge.storage_unit_id)}
    url = f"/wines/{ridge['id']}/lots/{ridge['fridge_lot']}/move"
    resp = auth_client.post(url, data=form, headers={**HTMX, "HX-Target": "move-lot-form"})
    assert resp.status_code == 422 and message in text(resp)
    assert lot_qty(session, ridge["fridge_lot"]) == 2


def test_move_another_wines_lot_is_a_404(auth_client, ridge):
    url = f"/wines/{ridge['id']}/lots/{ridge['other_lot']}/move"
    assert auth_client.get(url, headers=HTMX).status_code == 404
