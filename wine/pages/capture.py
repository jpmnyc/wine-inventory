"""Capture on the phone (`/capture`, DESIGN.md "Phone"): snap the front label,
set bottles and location, and it goes to the Inbox to be filled in on the
laptop. Bottles and location carry over to the next shot; Save and finish
puts the bottles back to one.

The photo is resized and its barcode read on the phone (static/capture.js);
both ride along with the form. OCR waits until the capture is opened in the
Inbox.
"""

from flask import current_app, flash, request, session, url_for
from werkzeug.datastructures import MultiDict

from wine.db import get_session
from wine.errors import APIError
from wine.models import StorageUnit
from wine.pages import bp
from wine.pages.common import render
from wine.pages.wine_form import _bottles, _redirect
from wine.services import captures as capture_svc
from wine.validation import ValidationError

# How a model's "must be …" names the field: "Photo must be a JPEG, …".
LABELS = {
    "photo": "Photo",
    "quantity": "Bottles",
    "storage_unit_id": "Location",
    "rack_number": "Rack",
    "note": "Note",
    "barcode": "Barcode",
}


@bp.get("/capture")
def capture():
    values = MultiDict(
        {
            "quantity": str(session.get("capture_quantity") or 1),
            "storage_unit_id": str(session.get("last_storage_unit_id") or ""),
            "rack_number": session.get("last_rack_number") or "",
        }
    )
    return render(
        "phone_capture.html",
        active="capture",
        title="Capture",
        values=values,
        errors={},
        storage_units=list(get_session().query(StorageUnit).order_by(StorageUnit.name)),
    )


@bp.post("/capture")
def save_capture():
    """Errors go to the page's message area, leaving the form (and its photo) as it was."""
    form = request.form
    photo = request.files.get("photo")
    if photo is None or not photo.filename:
        raise APIError(400, "validation_error", "Take a photo of the label first.")
    quantity = form.get("quantity", "").strip()
    if not quantity.isdigit() or int(quantity) < 1:
        raise APIError(400, "validation_error", "Enter a number of bottles.")
    unit = form.get("storage_unit_id", "").strip()
    if unit and not unit.isdigit():
        raise APIError(400, "validation_error", "Pick a location from the list.")
    fields = {
        "quantity": int(quantity),
        "storage_unit_id": int(unit) if unit else None,
        "rack_number": form.get("rack_number", "").strip() or None,
        "note": form.get("note", "").strip() or None,
        "barcode": form.get("barcode", "").strip() or None,
    }
    db = get_session()
    try:
        capture_svc.create_capture(db, current_app.config["DATA_DIR"], fields, photo.stream)
    except ValidationError as exc:
        db.rollback()
        label = LABELS.get(exc.field, exc.field)
        raise APIError(400, "validation_error", f"{label} {exc.message}.") from None

    n = fields["quantity"]
    session["last_storage_unit_id"] = fields["storage_unit_id"]
    session["last_rack_number"] = fields["rack_number"]
    if form.get("then") == "finish":
        session.pop("capture_quantity", None)
        flash(f"Saved {n} {_bottles(n)} to the Inbox.")
        return _redirect(url_for("pages.inbox"))
    session["capture_quantity"] = n
    flash(f"Saved {n} {_bottles(n)} to the Inbox. Next bottle.")
    return _redirect(url_for("pages.capture"))
