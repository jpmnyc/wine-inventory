from datetime import date

from flask import Blueprint, current_app

from wine.api.common import list_response, page_args, parse_body, parse_query
from wine.db import get_session
from wine.schemas.queries import WineListQuery
from wine.schemas.wines import WineCreateIn, WineListItemOut, WineOut, WineUpdateIn
from wine.services import wines as svc
from wine.services.captures import inbox_bottles
from wine.services.inventory import WineFilters, search_wines
from wine.services.settings import get_settings

bp = Blueprint("wines", __name__, url_prefix="/wines")


def _soon_years() -> int:
    return get_settings(get_session()).drink_soon_years


def _out(wine) -> dict:
    return WineOut.dump(svc.wine_detail(wine, date.today(), _soon_years()))


@bp.get("")
def list_wines():
    query = parse_query(WineListQuery)
    page = page_args()
    filters = WineFilters(
        q=query.q,
        types=query.type,
        country=query.country,
        region=query.region,
        varietal_id=query.varietal_id,
        storage_unit_id=query.storage_unit_id,
        vintage_min=query.vintage_min,
        vintage_max=query.vintage_max,
        in_stock=query.in_stock,
        drink_statuses=query.drink_status,
    )
    items, total = search_wines(
        get_session(),
        filters,
        sort=query.sort,
        limit=page.limit,
        offset=page.offset,
        today=date.today(),
        soon_years=_soon_years(),
    )
    response = list_response([WineListItemOut.dump(i) for i in items], total, page)
    # Captured but not yet processed: shown beside the totals, never in them.
    response["inbox_bottles"] = inbox_bottles(get_session())
    return response


@bp.post("")
def create_wine():
    body = parse_body(WineCreateIn)
    fields = body.model_dump(exclude_unset=True, exclude={"varietals"})
    wine = svc.create_wine(get_session(), fields, body.varietals)
    return _out(wine), 201


@bp.get("/<int:wine_id>")
def get_wine(wine_id: int):
    return _out(svc.get_wine(get_session(), wine_id))


@bp.patch("/<int:wine_id>")
def update_wine(wine_id: int):
    body = parse_body(WineUpdateIn)
    fields = body.model_dump(exclude_unset=True, exclude={"varietals"})
    blend = body.varietals if "varietals" in body.model_fields_set else None
    if blend is None and "varietals" in body.model_fields_set:
        blend = []  # explicit null clears the blend, same as []
    wine = svc.update_wine(get_session(), wine_id, fields, blend)
    return _out(wine)


@bp.delete("/<int:wine_id>")
def delete_wine(wine_id: int):
    svc.delete_wine(get_session(), wine_id, current_app.config["DATA_DIR"])
    return "", 204
