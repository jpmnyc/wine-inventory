from flask import Blueprint

from wine.api.photos import _upload
from wine.errors import APIError
from wine.services.ocr import OCRUnavailable, read_label

bp = Blueprint("ocr", __name__, url_prefix="/ocr")


@bp.post("/label")
def ocr_label():
    """Multipart upload (field 'photo') -> {"text", "vintage_guess"}. Nothing is stored."""
    try:
        result = read_label(_upload())
    except OCRUnavailable as exc:
        raise APIError(503, "ocr_unavailable", str(exc)) from None
    return {"text": result.text, "vintage_guess": result.vintage_guess}
