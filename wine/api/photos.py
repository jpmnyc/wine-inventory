from flask import Blueprint, abort, current_app, request, send_from_directory

from wine.api.common import validation_failed
from wine.api.tastings import _out as tasting_out
from wine.api.wines import _out as wine_out
from wine.db import get_session
from wine.services import photos as svc
from wine.services.wines import get_wine

bp = Blueprint("photos", __name__)

# Uploads are multipart/form-data with the file in this field. The CSRF check
# (task 2.2) requires the X-Requested-With header on these requests.
FIELD = "photo"


def _upload():
    """The uploaded file's stream from the 'photo' form field (also used by OCR)."""
    file = request.files.get(FIELD)
    if file is None or not file.filename:
        raise validation_failed({FIELD: "attach an image file in the 'photo' form field"})
    return file.stream


def _data_dir():
    return current_app.config["DATA_DIR"]


@bp.post("/wines/<int:wine_id>/label-photo")
def upload_label_photo(wine_id: int):
    wine = svc.set_label_photo(get_session(), _data_dir(), wine_id, _upload())
    return wine_out(get_wine(get_session(), wine.id))


@bp.delete("/wines/<int:wine_id>/label-photo")
def delete_label_photo(wine_id: int):
    wine = svc.set_label_photo(get_session(), _data_dir(), wine_id, None)
    return wine_out(get_wine(get_session(), wine.id))


@bp.post("/tastings/<int:tasting_id>/photo")
def upload_tasting_photo(tasting_id: int):
    return tasting_out(svc.set_tasting_photo(get_session(), _data_dir(), tasting_id, _upload()))


@bp.delete("/tastings/<int:tasting_id>/photo")
def delete_tasting_photo(tasting_id: int):
    return tasting_out(svc.set_tasting_photo(get_session(), _data_dir(), tasting_id, None))


@bp.get("/photos/<filename>")
def get_photo(filename: str):
    if not svc.is_photo_filename(filename):
        abort(404)
    response = send_from_directory(svc.uploads_dir(_data_dir()), filename, mimetype="image/jpeg")
    # Names are random and never reused, so the content behind a URL never changes.
    response.headers["Cache-Control"] = "private, max-age=31536000, immutable"
    return response
