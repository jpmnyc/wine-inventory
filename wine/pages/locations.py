"""Locations (`/locations`): each storage unit rack by rack, and the stock count.

The count lives on the server (wine/services/counts.py), so it can be started
on the phone and carried on, or finished, on the laptop. Its first change
starts it. Every button re-renders the page's `#locations` part; the unit
being shown rides along with each request (hx-vals on that element).
"""

from flask import current_app, flash, request, url_for

from wine.db import get_session
from wine.errors import APIError
from wine.pages import bp
from wine.pages.common import is_fragment_request, render
from wine.pages.wine_form import _bottles, _redirect
from wine.services import captures as capture_svc
from wine.services import counts as count_svc
from wine.services.locations import locations_view, search_for_rack


def _int(name: str, required: bool = True) -> int | None:
    value = request.values.get(name, "").strip()
    if not value and not required:
        return None
    try:
        return int(value)
    except ValueError:
        raise APIError(400, "validation_error", f"{name} must be a whole number") from None


def _rack() -> str | None:
    """The rack a request is about; "" is the lots with no rack set."""
    return request.values.get("rack", "").strip() or None


def _page(status: int = 200, **extra):
    unit_id = _int("unit", required=False)
    view = locations_view(get_session(), unit_id)
    return render(
        "locations.html",
        "_locations.html",
        status,
        active="locations",
        title="Locations",
        view=view,
        oob_flash=is_fragment_request(),
        **extra,
    )


@bp.get("/locations")
def locations():
    return _page()


# --- − / + / Found one here / Counted ----------------------------------------------------


@bp.post("/locations/lots/<int:lot_id>/step")
def count_step(lot_id: int):
    direction = _int("direction")
    if direction not in (-1, 1):
        raise APIError(400, "validation_error", "direction must be -1 or 1")
    count_svc.step(get_session(), lot_id, direction)
    return _page()


@bp.get("/locations/found")
def found_picker():
    """The "Found one here" panel for one rack."""
    unit_id = _int("unit")
    return render(
        "_found_picker.html",
        view=locations_view(get_session(), unit_id),
        rack=_rack(),
    )


@bp.get("/locations/found/search")
def found_search():
    unit_id = _int("unit")
    rack = _rack()
    q = request.args.get("q", "")
    return render(
        "_found_results.html",
        results=search_for_rack(get_session(), q, unit_id, rack),
        q=q,
        rack=rack,
    )


@bp.post("/locations/found")
def found_here():
    """From Not found yet (`lot_id`), or a cellar wine not missing (`wine_id`)."""
    db = get_session()
    unit_id = _int("unit")
    if request.form.get("lot_id"):
        count_svc.place(db, _int("lot_id"), unit_id, _rack())
    else:
        count_svc.found_here(db, _int("wine_id"), unit_id, _rack())
    return _page()


@bp.post("/locations/found/new")
def found_new_wine():
    """A wine not in the cellar: it goes to the Inbox on this rack, to fill in later."""
    db = get_session()
    unit_id = _int("unit")
    form = request.form
    errors = {}
    producer = form.get("producer", "").strip()
    if not producer:
        errors["producer"] = "Enter the producer."
    vintage = form.get("vintage", "").strip()
    if vintage and not vintage.isdigit():
        errors["vintage"] = "Enter a year, or leave it empty."
    quantity = form.get("quantity", "1").strip() or "1"
    if not quantity.isdigit() or int(quantity) < 1:
        errors["quantity"] = "Enter a number of bottles."
    if errors:
        raise APIError(400, "validation_error", " ".join(errors.values()))
    capture = capture_svc.create_capture(
        db,
        current_app.config["DATA_DIR"],
        {
            "producer": producer,
            "wine_name": form.get("wine_name", "").strip() or None,
            "vintage": int(vintage) if vintage else None,
            "quantity": int(quantity),
            "storage_unit_id": unit_id,
            "rack_number": _rack(),
            "note": "Found during a stock count",
        },
    )
    n = capture.quantity
    flash(f"{n} {_bottles(n)} of {producer} added to the Inbox, to fill in the details there.")
    return _page()


@bp.delete("/locations/changes/<int:change_id>")
def undo_change(change_id: int):
    count_svc.remove_change(get_session(), change_id)
    return _page()


@bp.put("/locations/racks")
def tick_rack():
    db = get_session()
    count_svc.ensure_count(db)
    count_svc.set_rack_counted(db, _int("unit"), _rack(), bool(request.form.get("counted")))
    return _page()


# --- finish / cancel ---------------------------------------------------------------------


@bp.get("/locations/finish")
def finish_page():
    db = get_session()
    if count_svc.current_count(db) is None:
        return _redirect(url_for("pages.locations"))
    view = locations_view(db, _int("unit", required=False))
    return render("count_finish.html", active="locations", title="Finish count", view=view)


@bp.post("/locations/finish")
def finish():
    resolutions = {
        int(key.removeprefix("resolution-")): value
        for key, value in request.form.items()
        if key.startswith("resolution-") and key.removeprefix("resolution-").isdigit()
    }
    summary = count_svc.finish_count(get_session(), resolutions)
    parts = ["Count finished."]
    if summary["bottles_drunk"]:
        parts.append(f"{summary['bottles_drunk']} logged as drunk.")
    if summary["bottles_gone"]:
        parts.append(f"{summary['bottles_gone']} removed.")
    if summary["bottles_not_found"]:
        parts.append(f"{summary['bottles_not_found']} still not found.")
    flash(" ".join(parts))
    return _redirect(_back_url())


@bp.delete("/locations/count")
def cancel_count():
    count_svc.cancel_count(get_session())
    flash("Count cancelled. Nothing was changed.")
    return _redirect(_back_url())


def _back_url() -> str:
    unit_id = _int("unit", required=False)
    return url_for("pages.locations", unit=unit_id) if unit_id else url_for("pages.locations")
