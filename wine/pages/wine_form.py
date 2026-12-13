"""Add wine (`/wines/new`), edit wine (`/wines/<id>/edit`), and add or edit a
wine's bottles (lots).

One form for adding and editing. Adding also takes the first bottles (a new
lot), and offers "add bottles to that wine" when the producer and vintage are
already in the cellar. The label photo, barcode and OCR helpers beside the
form are JavaScript (static/wine_form.js) calling the JSON API; the photo
itself rides along with the form when it's saved.
"""

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from flask import current_app, flash, request, session, url_for
from werkzeug.datastructures import MultiDict

from wine.db import get_session
from wine.errors import APIError
from wine.exceptions import NotFoundError
from wine.models import BottleLot, StorageUnit, WineType
from wine.pages import bp
from wine.pages.common import render
from wine.pages.wine import CELLAR_CHANGED, _wine_page
from wine.services import lots as lot_svc
from wine.services import photos as photo_svc
from wine.services import wines as wine_svc
from wine.services.reference import varietals_by_name
from wine.validation import ValidationError

WINE_TEXT = ("producer", "wine_name", "wine_type", "region", "country", "barcode", "notes")
WINE_INT = ("vintage", "volume_ml", "drink_from_year", "drink_to_year")
# Model field names → the form's names, for errors raised by the models.
FORM_NAMES = {"purchase_price_cents": "price", "varietals": "grape"}
DEFAULT_VOLUME_ML = 750


@dataclass(frozen=True)
class BlendRow:
    varietal_id: int
    percentage: float | None


# --- parsing ------------------------------------------------------------------------


def _text(form: MultiDict, name: str) -> str | None:
    return (form.get(name) or "").strip() or None


def _number(form: MultiDict, name: str, kind: type, errors: dict[str, str]) -> Any:
    raw = _text(form, name)
    if raw is None:
        return None
    try:
        return kind(raw)
    except ValueError:
        errors[name] = "Enter a whole number." if kind is int else "Enter a number."
        return None


def parse_wine(form: MultiDict) -> tuple[dict[str, Any], list[tuple[str, float | None]], dict]:
    """The wine's fields and blend (grape name, percentage) from the form, plus
    every problem found, field → message."""
    errors: dict[str, str] = {}
    fields: dict[str, Any] = {name: _text(form, name) for name in WINE_TEXT}
    for name in WINE_INT:
        fields[name] = _number(form, name, int, errors)
    fields["abv"] = _number(form, "abv", float, errors)
    if fields["volume_ml"] is None:
        fields["volume_ml"] = DEFAULT_VOLUME_ML
    if not fields["producer"]:
        errors["producer"] = "Enter the producer."
    if not fields["country"]:
        errors["country"] = "Enter the country."
    if fields["wine_type"] not in {t.value for t in WineType}:
        errors["wine_type"] = "Choose a type."

    blend = []
    for name, pct in zip(form.getlist("grape"), form.getlist("percentage"), strict=False):
        if not name.strip():
            continue
        try:
            blend.append((name, float(pct) if pct.strip() else None))
        except ValueError:
            errors["grape"] = f"The percentage for {name.strip()} isn't a number."
    return fields, blend, errors


def parse_price(raw: str | None) -> int | None:
    """ "45", "$45.50", "1,200" → cents. ValueError if it isn't money."""
    if not raw:
        return None
    try:
        amount = Decimal(raw.replace("$", "").replace(",", "").strip())
    except InvalidOperation:
        raise ValueError(raw) from None
    if amount < 0 or amount.as_tuple().exponent < -2:
        raise ValueError(raw)
    return int(amount * 100)


def parse_lot(form: MultiDict) -> tuple[dict[str, Any], dict[str, str]]:
    errors: dict[str, str] = {}
    fields: dict[str, Any] = {
        "quantity": _number(form, "quantity", int, errors),
        "purchase_source": _text(form, "purchase_source"),
        "storage_unit_id": _number(form, "storage_unit_id", int, errors),
        "rack_number": _text(form, "rack_number"),
    }
    if fields["quantity"] is None and "quantity" not in errors:
        errors["quantity"] = "How many bottles?"
    try:
        fields["purchase_price_cents"] = parse_price(_text(form, "price"))
    except ValueError:
        errors["price"] = "Enter a price like 45 or 45.50."
    raw_date = _text(form, "purchase_date")
    try:
        fields["purchase_date"] = dt.date.fromisoformat(raw_date) if raw_date else None
    except ValueError:
        errors["purchase_date"] = "Enter a date."
    return fields, errors


def _blend(names_and_pcts: list[tuple[str, float | None]]) -> list[BlendRow]:
    varietals = varietals_by_name(get_session(), [name for name, _ in names_and_pcts])
    return [BlendRow(v.id, pct) for v, (_, pct) in zip(varietals, names_and_pcts, strict=True)]


def _model_error(exc: ValidationError) -> dict[str, str]:
    """A model's "must be …" as a sentence under the form's field."""
    message = exc.message[:1].upper() + exc.message[1:].rstrip(".") + "."
    return {FORM_NAMES.get(exc.field, exc.field): message}


def _remember_location(lot: dict[str, Any]) -> None:
    """The next form starts where this one put its bottles."""
    session["last_storage_unit_id"] = lot.get("storage_unit_id")
    session["last_rack_number"] = lot.get("rack_number")


def _redirect(url: str):
    if request.headers.get("HX-Request"):
        return "", 204, {"HX-Redirect": url}
    return "", 303, {"Location": url}


# --- rendering ------------------------------------------------------------------------


def _form_context(**extra: Any) -> dict[str, Any]:
    db = get_session()
    return {
        "suggestions": wine_svc.form_suggestions(db),
        "storage_units": list(db.query(StorageUnit).order_by(StorageUnit.name)),
        "wine_types": [t.value for t in WineType],
        "errors": {},
        **extra,
    }


def _new_values() -> MultiDict:
    return MultiDict(
        {
            "quantity": "1",
            "purchase_date": dt.date.today().isoformat(),
            "storage_unit_id": str(session.get("last_storage_unit_id") or ""),
            "rack_number": session.get("last_rack_number") or "",
        }
    )


def _wine_values(wine) -> MultiDict:
    values = MultiDict(
        {
            name: "" if getattr(wine, name) is None else str(getattr(wine, name))
            for name in (*WINE_TEXT, *WINE_INT, "abv")
        }
    )
    values["wine_type"] = wine.wine_type.value
    for wv in wine.varietals:
        values.add("grape", wv.varietal.name)
        values.add("percentage", "" if wv.percentage is None else f"{wv.percentage:g}")
    return values


def _form(status: int = 200, **context: Any):
    return render("wine_form.html", "_wine_form.html", status, **_form_context(**context))


# --- add a wine ------------------------------------------------------------------------------


@bp.get("/wines/new")
def add_wine():
    return _form(active="add", title="Add wine", wine=None, values=_new_values())


@bp.post("/wines/new")
def create_wine():
    form = request.form
    fields, blend, errors = parse_wine(form)
    lot, lot_errors = parse_lot(form)
    errors |= lot_errors
    page = {"active": "add", "title": "Add wine", "wine": None, "values": form}
    if errors:
        return _form(422, errors=errors, **page)

    db = get_session()
    if not form.get("confirm_new"):
        similar = wine_svc.find_similar(db, fields["producer"], fields["vintage"])
        if similar:
            return _form(409, similar=similar, **page)
    try:
        wine = wine_svc.build_wine(db, fields, _blend(blend))
        lot_svc.build_lot(db, wine, lot)
        db.commit()
    except ValidationError as exc:
        db.rollback()
        return _form(422, errors=_model_error(exc), **page)

    _save_photo(wine.id)
    _remember_location(lot)
    flash(f"Added {wine.producer} with {lot['quantity']} {_bottles(lot['quantity'])}.")
    return _redirect(url_for("pages.wine_detail", wine_id=wine.id))


@bp.get("/wines/new/similar")
def similar_wines():
    """The "you already have this" hint, refreshed as producer and vintage are typed."""
    producer = _text(request.args, "producer")
    errors: dict[str, str] = {}
    vintage = _number(request.args, "vintage", int, errors)
    similar = wine_svc.find_similar(get_session(), producer, vintage) if producer else []
    return render("_similar.html", "_similar.html", similar=similar if not errors else [])


# --- edit a wine -------------------------------------------------------------------------------


@bp.get("/wines/<int:wine_id>/edit")
def edit_wine(wine_id: int):
    wine = wine_svc.get_wine(get_session(), wine_id)
    return _form(active="cellar", title="Edit wine", wine=wine, values=_wine_values(wine))


@bp.post("/wines/<int:wine_id>/edit")
def update_wine(wine_id: int):
    db = get_session()
    wine = wine_svc.get_wine(db, wine_id)
    form = request.form
    fields, blend, errors = parse_wine(form)
    page = {"active": "cellar", "title": "Edit wine", "wine": wine, "values": form}
    if errors:
        return _form(422, errors=errors, **page)
    try:
        wine_svc.update_wine(db, wine_id, fields, _blend(blend))
    except ValidationError as exc:
        db.rollback()
        return _form(422, errors=_model_error(exc), **page)

    if form.get("remove_photo"):
        photo_svc.set_label_photo(db, current_app.config["DATA_DIR"], wine_id, None)
    _save_photo(wine_id)
    flash("Saved.")
    return _redirect(url_for("pages.wine_detail", wine_id=wine_id))


def _save_photo(wine_id: int) -> None:
    """Attach the uploaded label photo, if any. The wine is already saved, so a
    photo that can't be read is a warning, not a reason to lose the form."""
    file = request.files.get("photo")
    if file is None or not file.filename:
        return
    try:
        photo_svc.set_label_photo(
            get_session(), current_app.config["DATA_DIR"], wine_id, file.stream
        )
    except ValidationError as exc:
        get_session().rollback()
        flash(f"Saved, but the label photo wasn't: {exc.message}", "error")


# --- add bottles to an existing wine --------------------------------------------------------------


def _bottles(n: int) -> str:
    return "bottle" if n == 1 else "bottles"


@bp.get("/wines/<int:wine_id>/lots/new")
def add_bottles(wine_id: int):
    wine = wine_svc.get_wine(get_session(), wine_id)
    return render(
        "lot_form.html",
        "_lot_form.html",
        **_form_context(active="cellar", title="Add bottles", wine=wine, values=_new_values()),
    )


@bp.post("/wines/<int:wine_id>/lots")
def create_lot(wine_id: int):
    """From the wine's page or panel (re-renders it), or from the Add wine form's
    "add bottles to that wine" (goes to the wine)."""
    db = get_session()
    wine = wine_svc.get_wine(db, wine_id)
    lot, errors = parse_lot(request.form)
    from_add_form = "from_add_form" in request.form
    if not errors:
        try:
            lot_svc.create_lot(db, wine_id, lot)
        except ValidationError as exc:
            db.rollback()
            errors = _model_error(exc)
    if errors:
        if from_add_form:  # the fields are the Add form's; say what's wrong up top
            raise APIError(400, "validation_error", " ".join(errors.values()))
        context = _form_context(title="Add bottles", wine=wine, values=request.form, errors=errors)
        return render("lot_form.html", "_lot_form.html", 422, **context)

    _remember_location(lot)
    message = f"Added {lot['quantity']} {_bottles(lot['quantity'])}."
    if from_add_form or request.headers.get("HX-Target") != "add-bottles-form":
        flash(message)
        return _redirect(url_for("pages.wine_detail", wine_id=wine_id))
    body, status, headers = _wine_page(wine_id, headers=CELLAR_CHANGED, message=message)
    return body, status, {**headers, "HX-Retarget": "#wine", "HX-Reswap": "outerHTML"}


# --- edit a lot (move it, correct its count or price) ---------------------------------------------


def _lot_of(wine_id: int, lot_id: int) -> BottleLot:
    lot = lot_svc.get_lot(get_session(), lot_id)
    if lot.wine_id != wine_id:
        raise NotFoundError("lot", lot_id)
    return lot


def _lot_values(lot: BottleLot) -> MultiDict:
    cents = lot.purchase_price_cents
    return MultiDict(
        {
            "quantity": str(lot.quantity),
            "storage_unit_id": str(lot.storage_unit_id or ""),
            "rack_number": lot.rack_number or "",
            "price": "" if cents is None else f"{cents // 100}.{cents % 100:02d}",
            "purchase_date": lot.purchase_date.isoformat() if lot.purchase_date else "",
            "purchase_source": lot.purchase_source or "",
        }
    )


@bp.get("/wines/<int:wine_id>/lots/<int:lot_id>/edit")
def edit_lot(wine_id: int, lot_id: int):
    wine = wine_svc.get_wine(get_session(), wine_id)
    lot = _lot_of(wine_id, lot_id)
    return render(
        "lot_form.html",
        "_lot_form.html",
        **_form_context(
            active="cellar", title="Edit bottles", wine=wine, lot=lot, values=_lot_values(lot)
        ),
    )


@bp.post("/wines/<int:wine_id>/lots/<int:lot_id>/edit")
def update_lot(wine_id: int, lot_id: int):
    """Every field is on the form, so a blank one clears it (e.g. no location)."""
    db = get_session()
    wine = wine_svc.get_wine(db, wine_id)
    lot = _lot_of(wine_id, lot_id)
    fields, errors = parse_lot(request.form)
    if not errors:
        try:
            lot_svc.update_lot(db, lot_id, fields)
        except ValidationError as exc:
            db.rollback()
            errors = _model_error(exc)
    if errors:
        context = _form_context(
            title="Edit bottles", wine=wine, lot=lot, values=request.form, errors=errors
        )
        return render("lot_form.html", "_lot_form.html", 422, **context)

    if request.headers.get("HX-Target") != "edit-lot-form":
        flash("Saved.")
        return _redirect(url_for("pages.wine_detail", wine_id=wine_id))
    body, status, headers = _wine_page(wine_id, headers=CELLAR_CHANGED, message="Saved.")
    return body, status, {**headers, "HX-Retarget": "#wine", "HX-Reswap": "outerHTML"}


# --- move one (or a few) bottles to another location ---------------------------------------------


@bp.get("/wines/<int:wine_id>/lots/<int:lot_id>/move")
def move_lot_form(wine_id: int, lot_id: int):
    wine = wine_svc.get_wine(get_session(), wine_id)
    lot = _lot_of(wine_id, lot_id)
    return render(
        "lot_form.html",
        "_move_form.html",
        **_form_context(
            active="cellar",
            title="Move bottles",
            form_template="_move_form.html",
            wine=wine,
            lot=lot,
            values=MultiDict({"quantity": "1", "storage_unit_id": "", "rack_number": ""}),
        ),
    )


@bp.post("/wines/<int:wine_id>/lots/<int:lot_id>/move")
def move_lot(wine_id: int, lot_id: int):
    db = get_session()
    wine = wine_svc.get_wine(db, wine_id)
    lot = _lot_of(wine_id, lot_id)
    errors: dict[str, str] = {}
    quantity = _number(request.form, "quantity", int, errors)
    unit_id = _number(request.form, "storage_unit_id", int, errors)
    rack = _text(request.form, "rack_number")
    moved_to = None
    if not errors:
        try:
            moved_to = lot_svc.move_bottles(
                db, lot_id, quantity=quantity or 1, storage_unit_id=unit_id, rack_number=rack
            )
        except ValidationError as exc:
            db.rollback()
            errors = _model_error(exc)
    if errors:
        context = _form_context(
            title="Move bottles",
            form_template="_move_form.html",
            wine=wine,
            lot=lot,
            values=request.form,
            errors=errors,
        )
        return render("lot_form.html", "_move_form.html", 422, **context)

    where = moved_to.storage_unit.name if moved_to.storage_unit else "no location"
    if moved_to.rack_number:
        where += f", rack {moved_to.rack_number}"
    n = quantity or 1
    message = f"Moved {'one' if n == 1 else n} {_bottles(n)} to {where}."
    if request.headers.get("HX-Target") != "move-lot-form":
        flash(message)
        return _redirect(url_for("pages.wine_detail", wine_id=wine_id))
    body, status, headers = _wine_page(wine_id, headers=CELLAR_CHANGED, message=message)
    return body, status, {**headers, "HX-Retarget": "#wine", "HX-Reswap": "outerHTML"}
