"""The Inbox (`/inbox`): bottles captured on the phone, turned into wines on the laptop.

Opening a capture reads its label (once, cached) and looks for matching
wines. The same wine is one click ("Add these bottles to this wine");
another vintage can fill the form with that wine's details; otherwise the
Add wine form, prefilled from the capture, creates the wine and its lot.
Each save goes on to the next capture.
"""

from typing import Any

from flask import current_app, flash, request, url_for
from sqlalchemy import select
from werkzeug.datastructures import MultiDict

from wine.db import fold, get_session
from wine.errors import APIError
from wine.models import Capture
from wine.pages import bp
from wine.pages.common import render
from wine.pages.display import local, printed_barcode
from wine.pages.wine_form import (
    _blend,
    _bottles,
    _form_context,
    _model_error,
    _redirect,
    _wine_values,
    parse_lot,
    parse_wine,
)
from wine.services import captures as capture_svc
from wine.validation import ValidationError

# The wine details "Use its details" copies from another vintage; the vintage,
# drinking window, ABV, barcode and notes belong to that bottling only.
COPIED_FROM_OTHER_VINTAGE = ("producer", "wine_name", "wine_type", "country", "region", "volume_ml")


def _data_dir():
    return current_app.config["DATA_DIR"]


def _capture_values(capture: Capture, like=None, best=None) -> MultiDict:
    """The form as the capture leaves it: what was typed or read, and its bottles."""
    values = MultiDict()
    if like is not None:  # another vintage of the same wine: start from its details
        theirs = _wine_values(like)
        for name in COPIED_FROM_OTHER_VINTAGE:
            values[name] = theirs.get(name, "")
        for grape, pct in zip(theirs.getlist("grape"), theirs.getlist("percentage"), strict=True):
            values.add("grape", grape)
            values.add("percentage", pct)
    for name in ("producer", "wine_name"):
        if getattr(capture, name) and not values.get(name):
            values[name] = getattr(capture, name)
    if best is not None:
        # The best match's producer is the likely start even if this turns out
        # to be a new wine (nothing typed: it was read off the label), and a
        # producer's wines share its country.
        if not values.get("producer"):
            values["producer"] = best.producer
        if not values.get("country") and fold(values["producer"]) == fold(best.producer):
            values["country"] = best.country
    vintage = capture.vintage if capture.vintage is not None else capture.vintage_guess
    values["vintage"] = "" if vintage is None else str(vintage)
    values["barcode"] = printed_barcode(capture.barcode) or ""
    values["quantity"] = str(capture.quantity)
    values["storage_unit_id"] = str(capture.storage_unit_id or "")
    values["rack_number"] = capture.rack_number or ""
    values["purchase_date"] = local(capture.captured_at).date().isoformat()
    return values


def _capture_page(capture: Capture, status: int = 200, values=None, **extra: Any):
    db = get_session()
    ocr_status = capture_svc.ensure_ocr(db, _data_dir(), capture)
    matches = capture_svc.find_matches(db, capture)
    like = None
    if values is None:
        like_id = request.args.get("like", type=int)
        like = next((m.wine for m in matches if m.wine.id == like_id), None)
        values = _capture_values(capture, like, matches[0].wine if matches else None)
    context = _form_context(
        active="inbox",
        title="Process capture",
        wine=None,
        capture=capture,
        values=values,
        ocr_status=ocr_status,
        matches=matches,
        bottles=capture_svc.bottles_by_wine(db, [m.wine.id for m in matches]),
        like=like,
        form_action=url_for("pages.process_capture", capture_id=capture.id),
        cancel_url=url_for("pages.inbox"),
        **extra,
    )
    return render("capture.html", "_wine_form.html", status, **context)


def _next_url(after_id: int) -> str:
    """The capture after this one in the Inbox's order (newest first), else the
    newest left, else the empty Inbox."""
    db = get_session()
    ids = list(
        db.scalars(select(Capture.id).order_by(Capture.captured_at.desc(), Capture.id.desc()))
    )
    if not ids:
        return url_for("pages.inbox")
    later = [i for i in ids if i < after_id]
    return url_for("pages.capture_detail", capture_id=(later or ids)[0])


# --- the list -------------------------------------------------------------------------------


@bp.get("/inbox")
def inbox():
    db = get_session()
    captures, _ = capture_svc.list_captures(db, limit=500, offset=0)
    return render(
        "inbox.html",
        active="inbox",
        title="Inbox",
        captures=captures,
        bottles=capture_svc.inbox_bottles(db),
    )


# --- one capture --------------------------------------------------------------------------------


@bp.get("/inbox/<int:capture_id>")
def capture_detail(capture_id: int):
    return _capture_page(capture_svc.get_capture(get_session(), capture_id))


@bp.post("/inbox/<int:capture_id>/process")
def process_capture(capture_id: int):
    """Into an existing wine (`wine_id`, from a match) or a new one (the form)."""
    db = get_session()
    capture = capture_svc.get_capture(db, capture_id)
    form = request.form
    lot, errors = parse_lot(form)

    if form.get("wine_id"):
        if errors:  # the fields are the form's; say what's wrong up top
            raise APIError(400, "validation_error", " ".join(errors.values()))
        wine, lot_obj = capture_svc.process_capture(
            db, _data_dir(), capture_id, wine_id=int(form["wine_id"]), lot_fields=lot
        )
    else:
        fields, blend, wine_errors = parse_wine(form)
        errors |= wine_errors
        if errors:
            return _capture_page(capture, 422, values=form, errors=errors)
        try:
            wine, lot_obj = capture_svc.process_capture(
                db,
                _data_dir(),
                capture_id,
                wine_fields=fields,
                blend=_blend(blend),
                lot_fields=lot,
            )
        except ValidationError as exc:  # already rolled back by the service
            return _capture_page(capture, 422, values=form, errors=_model_error(exc))

    name = " ".join(str(p) for p in (wine.producer, wine.wine_name, wine.vintage or "NV") if p)
    flash(f"Added {lot_obj.quantity} {_bottles(lot_obj.quantity)} of {name}.")
    return _redirect(_next_url(capture_id))


@bp.delete("/inbox/<int:capture_id>")
def discard_capture(capture_id: int):
    capture_svc.delete_capture(get_session(), _data_dir(), capture_id)
    flash("Capture discarded.")
    return _redirect(_next_url(capture_id))
