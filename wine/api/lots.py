from flask import Blueprint

from wine.api.common import parse_body
from wine.db import get_session
from wine.schemas.lots import LotCreateIn, LotDetailOut, LotUpdateIn
from wine.services import lots as svc

bp = Blueprint("lots", __name__)


@bp.post("/wines/<int:wine_id>/lots")
def create_lot(wine_id: int):
    body = parse_body(LotCreateIn)
    lot = svc.create_lot(get_session(), wine_id, body.model_dump(exclude_unset=True))
    return LotDetailOut.dump(lot), 201


@bp.get("/lots/<int:lot_id>")
def get_lot(lot_id: int):
    return LotDetailOut.dump(svc.get_lot(get_session(), lot_id))


@bp.patch("/lots/<int:lot_id>")
def update_lot(lot_id: int):
    body = parse_body(LotUpdateIn)
    lot = svc.update_lot(get_session(), lot_id, body.model_dump(exclude_unset=True))
    return LotDetailOut.dump(lot)


@bp.delete("/lots/<int:lot_id>")
def delete_lot(lot_id: int):
    svc.delete_lot(get_session(), lot_id)
    return "", 204
