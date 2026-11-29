"""Wine detail (`/wines/<id>`): a full page, or the side panel next to the Cellar.

Both are `_wine.html`. Its actions (Opened one, Undo, edit or delete a
tasting) re-render it in place and fire `cellar-changed`, so the Cellar table
behind the panel refreshes its counts too.
"""

import datetime as dt

import pydantic
from flask import current_app, request, url_for

from wine.api.common import parse_form
from wine.db import get_session
from wine.errors import APIError
from wine.exceptions import NotFoundError
from wine.models import TastingEvent
from wine.pages import bp
from wine.pages.common import form_errors, render
from wine.services import tastings as tasting_svc
from wine.services import wines as wine_svc
from wine.services.settings import get_settings
from wine.validation import ValidationError

CELLAR_CHANGED = {"HX-Trigger": "cellar-changed"}


class TastingFormIn(pydantic.BaseModel):
    """The tasting edit form. Blank fields clear the value (unknown date, no rating)."""

    date: dt.date | None = None
    rating: float | None = None
    notes: str | None = None


def _wine_page(wine_id: int, status: int = 200, headers: dict | None = None, **extra):
    session = get_session()
    wine = wine_svc.get_wine(session, wine_id)
    detail = wine_svc.wine_detail(wine, dt.date.today(), get_settings(session).drink_soon_years)
    in_panel = request.headers.get("HX-Target") == "panel" or "X-Panel" in request.headers
    body, status = render(
        "wine.html",
        "_wine.html",
        status,
        active="cellar",
        title=" ".join(str(p) for p in (wine.producer, wine.wine_name, wine.vintage) if p),
        wine=detail,
        lots_by_id={lot.id: lot for lot in wine.lots},
        in_panel=in_panel,
        **extra,
    )
    return body, status, headers or {}


def _tasting_of(wine_id: int, tasting_id: int) -> TastingEvent:
    tasting = tasting_svc.get_tasting(get_session(), tasting_id)
    if tasting.wine_id != wine_id:
        raise NotFoundError("tasting", tasting_id)
    return tasting


@bp.get("/wines/<int:wine_id>")
def wine_detail(wine_id: int):
    return _wine_page(wine_id)


@bp.post("/wines/<int:wine_id>/lots/<int:lot_id>/opened")
def opened_one(wine_id: int, lot_id: int):
    """Log a tasting that takes one bottle from this lot, dated today."""
    tasting = tasting_svc.log_tasting(get_session(), wine_id, bottle_lot_id=lot_id)
    return _wine_page(wine_id, headers=CELLAR_CHANGED, opened=tasting.id)


@bp.post("/wines/<int:wine_id>/follow-up")
def follow_up(wine_id: int):
    """Flag the wine to come back to (flag=1), or clear the flag (flag=0)."""
    flagged = request.form.get("flag") == "1"
    wine_svc.set_follow_up(get_session(), wine_id, flagged)
    if request.form.get("back") == "phone":
        return "", 204, {"HX-Redirect": url_for("pages.phone_wine", wine_id=wine_id)}
    message = "Flagged for follow-up." if flagged else "Follow-up flag cleared."
    return _wine_page(wine_id, headers=CELLAR_CHANGED, message=message)


@bp.delete("/wines/<int:wine_id>/tastings/<int:tasting_id>")
def delete_tasting(wine_id: int, tasting_id: int):
    """Delete a tasting; its bottle goes back into its lot. Also what Undo does."""
    _tasting_of(wine_id, tasting_id)
    lot = tasting_svc.delete_tasting(get_session(), tasting_id, current_app.config["DATA_DIR"])
    if "undo" in request.args:
        message = "Undone: the bottle is back in its lot."
    elif lot is not None:
        message = "Tasting deleted; its bottle is back in its lot."
    else:
        message = "Tasting deleted."
    return _wine_page(wine_id, headers=CELLAR_CHANGED, message=message)


# --- editing a tasting in place ------------------------------------------------------------


def _row(wine_id: int, tasting: TastingEvent, template: str = "_tasting.html", **extra):
    """One row of the tasting history, shown or being edited."""
    wine = wine_svc.get_wine(get_session(), wine_id)
    return render(
        template,
        template,
        extra.pop("status", 200),
        wine={"id": wine.id},
        t=wine_svc.tasting_detail(tasting),
        lots_by_id={lot.id: lot for lot in wine.lots},
        **extra,
    )


@bp.get("/wines/<int:wine_id>/tastings/<int:tasting_id>")
def tasting_row(wine_id: int, tasting_id: int):
    """Cancel on the edit form comes back here."""
    return _row(wine_id, _tasting_of(wine_id, tasting_id))


@bp.get("/wines/<int:wine_id>/tastings/<int:tasting_id>/edit")
def edit_tasting(wine_id: int, tasting_id: int):
    return _row(wine_id, _tasting_of(wine_id, tasting_id), "_tasting_form.html", errors={})


@bp.put("/wines/<int:wine_id>/tastings/<int:tasting_id>")
def update_tasting(wine_id: int, tasting_id: int):
    tasting = _tasting_of(wine_id, tasting_id)
    try:
        form = parse_form(TastingFormIn)
        tasting = tasting_svc.update_tasting(get_session(), tasting_id, form.model_dump())
    except (ValidationError, APIError) as exc:
        get_session().rollback()
        return _row(
            wine_id,
            tasting,
            "_tasting_form.html",
            status=422,
            errors=form_errors(exc),
            values=request.form,
        )
    return _row(wine_id, tasting)
