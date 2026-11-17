from flask import Blueprint, current_app

from wine.api.common import parse_body
from wine.db import get_session
from wine.models import BottleLot, TastingEvent
from wine.schemas.tastings import LotQuantityOut, TastingCreateIn, TastingDetailOut, TastingUpdateIn
from wine.services import tastings as svc
from wine.services.photos import photo_url

bp = Blueprint("tastings", __name__)


def _out(tasting: TastingEvent) -> dict:
    session = get_session()
    lot = session.get(BottleLot, tasting.bottle_lot_id) if tasting.bottle_lot_id else None
    return TastingDetailOut.dump(
        {
            "id": tasting.id,
            "wine_id": tasting.wine_id,
            "date": tasting.date,
            "rating": tasting.rating,
            "notes": tasting.notes,
            "bottle_lot_id": tasting.bottle_lot_id,
            "photo_url": photo_url(tasting.photo_path),
            "bottle_lot": lot,
        }
    )


@bp.post("/wines/<int:wine_id>/tastings")
def log_tasting(wine_id: int):
    body = parse_body(TastingCreateIn)
    tasting = svc.log_tasting(
        get_session(),
        wine_id,
        # Omitted → today; an explicit null → date unknown.
        date_=body.date if "date" in body.model_fields_set else svc.TODAY,
        rating=body.rating,
        notes=body.notes,
        bottle_lot_id=body.bottle_lot_id,
        consume=body.consume,
    )
    return _out(tasting), 201


@bp.get("/tastings/<int:tasting_id>")
def get_tasting(tasting_id: int):
    return _out(svc.get_tasting(get_session(), tasting_id))


@bp.patch("/tastings/<int:tasting_id>")
def update_tasting(tasting_id: int):
    body = parse_body(TastingUpdateIn)
    tasting = svc.update_tasting(get_session(), tasting_id, body.model_dump(exclude_unset=True))
    return _out(tasting)


@bp.delete("/tastings/<int:tasting_id>")
def delete_tasting(tasting_id: int):
    lot = svc.delete_tasting(get_session(), tasting_id, current_app.config["DATA_DIR"])
    # 200 with the restored lot so the client can update its bottle count.
    return {"bottle_lot": LotQuantityOut.dump(lot) if lot else None}
