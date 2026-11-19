"""Opened one on the phone (DESIGN.md "Phone"): `/` on a phone is a search with
Drink soon and Recently opened below. Tap a wine → where it is → Opened one
(→ which bottle, if it's in several places) → optional rating and note → Done,
or Undo. A normal case is three taps.

A phone is told apart by its user agent ("Mobi", as browsers advise); the
full Cellar table is always at `/wines`.
"""

from datetime import date

from flask import current_app, flash, request, url_for

from wine.db import get_session
from wine.errors import APIError
from wine.models import BottleLot
from wine.pages import bp
from wine.pages.common import render
from wine.pages.wine_form import _redirect
from wine.services import tastings as tasting_svc
from wine.services import wines as wine_svc
from wine.services.drink_window import DrinkStatus
from wine.services.inventory import WineFilters, search_wines, wine_items
from wine.services.settings import get_settings
from wine.validation import ValidationError

DRINK_SOON_LIMIT = 10
RESULTS_LIMIT = 40


def is_phone() -> bool:
    return "Mobi" in request.headers.get("User-Agent", "")


def _label(wine) -> str:
    return " ".join(str(p) for p in (wine.producer, wine.wine_name, wine.vintage or "NV") if p)


def _where(lot: BottleLot) -> str:
    unit = lot.storage_unit.name if lot.storage_unit else "no location"
    return f"{unit}, rack {lot.rack_number}" if lot.rack_number else unit


# --- home: search, Drink soon, Recently opened ------------------------------------------


def phone_home():
    session = get_session()
    today = date.today()
    soon_years = get_settings(session).drink_soon_years
    q = request.args.get("q", "").strip()
    context = {"q": q}
    if q:
        context["results"], context["found"] = search_wines(
            session, WineFilters(q=q), limit=RESULTS_LIMIT, today=today, soon_years=soon_years
        )
    else:
        soon = (DrinkStatus.DRINK_SOON, DrinkStatus.PAST)
        context["drink_soon"], _ = search_wines(
            session,
            WineFilters(drink_statuses=soon),
            sort="drink_to",
            limit=DRINK_SOON_LIMIT,
            today=today,
            soon_years=soon_years,
        )
        recent = tasting_svc.recently_opened(session)
        context["recent"] = wine_items(session, recent, today=today, soon_years=soon_years)
    return render(
        "phone_home.html", "_phone_results.html", active="cellar", title="Cellar", **context
    )


# --- one wine: where it is, Opened one ----------------------------------------------------


@bp.get("/opened/<int:wine_id>")
def phone_wine(wine_id: int):
    session = get_session()
    wine = wine_svc.get_wine(session, wine_id)
    lots = sorted(
        (lot for lot in wine.lots if lot.quantity > 0),
        key=lambda lot: (lot.storage_unit is None, _where(lot).casefold()),
    )
    detail = wine_svc.wine_detail(wine, date.today(), get_settings(session).drink_soon_years)
    return render(
        "phone_wine.html",
        active="cellar",
        title=_label(wine),
        wine=detail,
        lots=lots,
        last=next(iter(detail["tastings"]), None),
        choosing="which" in request.args and len(lots) > 1,
    )


@bp.post("/opened/<int:wine_id>/lots/<int:lot_id>")
def phone_opened(wine_id: int, lot_id: int):
    tasting = tasting_svc.log_tasting(get_session(), wine_id, bottle_lot_id=lot_id)
    return _redirect(url_for("pages.phone_rate", tasting_id=tasting.id))


# --- after opening: rating and note, Done or Undo ----------------------------------------


@bp.get("/opened/tastings/<int:tasting_id>")
def phone_rate(tasting_id: int):
    session = get_session()
    tasting = tasting_svc.get_tasting(session, tasting_id)
    lot = session.get(BottleLot, tasting.bottle_lot_id) if tasting.bottle_lot_id else None
    return render(
        "phone_rate.html",
        active="cellar",
        title="Opened one",
        tasting=tasting,
        wine=tasting.wine,
        label=_label(tasting.wine),
        lot=lot,
        where=_where(lot) if lot else None,
    )


@bp.put("/opened/tastings/<int:tasting_id>")
def phone_done(tasting_id: int):
    form = request.form
    fields = {"notes": form.get("notes", "").strip() or None}
    rating = form.get("rating", "").strip()
    try:
        fields["rating"] = float(rating) if rating else None
    except ValueError:
        raise APIError(400, "validation_error", "Pick a rating from the stars.") from None
    try:
        tasting = tasting_svc.update_tasting(get_session(), tasting_id, fields)
    except ValidationError as exc:
        get_session().rollback()
        raise APIError(400, "validation_error", f"Rating {exc.message}.") from None
    if tasting.rating is not None:
        stars = "star" if tasting.rating == 1 else "stars"
        flash(f"Saved, {tasting.rating:g} {stars}.")
    else:
        flash("Saved. You can rate it later.")
    return _redirect(url_for("pages.home"))


@bp.delete("/opened/tastings/<int:tasting_id>")
def phone_undo(tasting_id: int):
    session = get_session()
    wine_id = tasting_svc.get_tasting(session, tasting_id).wine_id
    lot = tasting_svc.delete_tasting(session, tasting_id, current_app.config["DATA_DIR"])
    flash(f"Undone. The bottle is back in {_where(lot)}." if lot else "Undone.")
    return _redirect(url_for("pages.phone_wine", wine_id=wine_id))
