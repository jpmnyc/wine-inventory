from flask import Blueprint, current_app, request

from wine.api.common import list_response, page_args, parse_body, parse_form
from wine.api.wines import _out as wine_out
from wine.db import get_session
from wine.models import Capture
from wine.schemas.captures import (
    CaptureCreateIn,
    CaptureDetailOut,
    CaptureFormIn,
    CaptureOut,
    CaptureProcessedOut,
    CaptureProcessIn,
    CaptureUpdateIn,
)
from wine.schemas.lots import LotDetailOut
from wine.services import captures as svc
from wine.services.photos import photo_url

bp = Blueprint("captures", __name__, url_prefix="/captures")


def _data_dir():
    return current_app.config["DATA_DIR"]


def _fields(c: Capture) -> dict:
    return {
        "id": c.id,
        "photo_url": photo_url(c.photo_path),
        "barcode": c.barcode,
        "quantity": c.quantity,
        "storage_unit": c.storage_unit,
        "rack_number": c.rack_number,
        "producer": c.producer,
        "wine_name": c.wine_name,
        "vintage": c.vintage,
        "note": c.note,
        "captured_at": c.captured_at,
    }


def _detail(c: Capture) -> dict:
    """Opening a capture reads its label (once) and looks for matching wines."""
    session = get_session()
    status = svc.ensure_ocr(session, _data_dir(), c)
    matches = svc.find_matches(session, c)
    bottles = svc.bottles_by_wine(session, [m.wine.id for m in matches])
    return CaptureDetailOut.dump(
        {
            **_fields(c),
            "ocr": {"status": status, "text": c.ocr_text, "vintage_guess": c.vintage_guess},
            "matches": [
                {
                    "kind": m.kind,
                    "matched_on": m.matched_on,
                    "wine": {
                        "id": m.wine.id,
                        "producer": m.wine.producer,
                        "wine_name": m.wine.wine_name,
                        "vintage": m.wine.vintage,
                        "wine_type": m.wine.wine_type,
                        "bottles_on_hand": bottles.get(m.wine.id, 0),
                    },
                }
                for m in matches
            ],
        }
    )


@bp.post("")
def create_capture():
    """Multipart (photo + form fields, X-Requested-With header) or JSON (no photo)."""
    photo = None
    if request.mimetype == "multipart/form-data":
        body = parse_form(CaptureFormIn)
        file = request.files.get("photo")
        if file is not None and file.filename:
            photo = file.stream
    else:
        body = parse_body(CaptureCreateIn)
    fields = body.model_dump(exclude_unset=True)
    capture = svc.create_capture(get_session(), _data_dir(), fields, photo)
    return CaptureOut.dump(_fields(capture)), 201


@bp.get("")
def list_captures():
    page = page_args()
    items, total = svc.list_captures(get_session(), page.limit, page.offset)
    response = list_response([CaptureOut.dump(_fields(c)) for c in items], total, page)
    response["bottles"] = svc.inbox_bottles(get_session())
    return response


@bp.get("/<int:capture_id>")
def get_capture(capture_id: int):
    return _detail(svc.get_capture(get_session(), capture_id))


@bp.patch("/<int:capture_id>")
def update_capture(capture_id: int):
    body = parse_body(CaptureUpdateIn)
    capture = svc.update_capture(get_session(), capture_id, body.model_dump(exclude_unset=True))
    return CaptureOut.dump(_fields(capture))


@bp.delete("/<int:capture_id>")
def delete_capture(capture_id: int):
    svc.delete_capture(get_session(), _data_dir(), capture_id)
    return "", 204


@bp.post("/<int:capture_id>/process")
def process_capture(capture_id: int):
    body = parse_body(CaptureProcessIn)
    wine_fields = blend = None
    if body.wine is not None:
        wine_fields = body.wine.model_dump(exclude_unset=True, exclude={"varietals"})
        blend = body.wine.varietals
    wine, lot = svc.process_capture(
        get_session(),
        _data_dir(),
        capture_id,
        wine_id=body.wine_id,
        wine_fields=wine_fields,
        blend=blend,
        lot_fields=body.lot.model_dump(exclude_unset=True),
    )
    return CaptureProcessedOut.dump({"wine": wine_out(wine), "lot": LotDetailOut.dump(lot)}), 201
