from datetime import date

from flask import Blueprint

from wine.api.common import parse_body
from wine.db import get_session
from wine.schemas.wines import WineCreateIn, WineOut, WineUpdateIn
from wine.services import wines as svc

bp = Blueprint("wines", __name__, url_prefix="/wines")


def _out(wine) -> dict:
    return WineOut.dump(svc.wine_detail(wine, date.today()))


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
    svc.delete_wine(get_session(), wine_id)
    return "", 204
