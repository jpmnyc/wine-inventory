from flask import Blueprint, current_app

from wine.db import get_session
from wine.errors import APIError
from wine.services.barcode import ProviderError, UpcItemDb, lookup_barcode

bp = Blueprint("barcode", __name__, url_prefix="/barcode")


def provider():
    # Swappable (tests install a fake); defaults to the UPCitemdb free trial.
    return current_app.extensions.setdefault("barcode_provider", UpcItemDb())


@bp.get("/<code>")
def lookup(code: str):
    try:
        return lookup_barcode(get_session(), code, provider())
    except ProviderError as exc:
        raise APIError(
            503,
            "barcode_lookup_unavailable",
            "The barcode service couldn't be reached; enter the details manually.",
            {"reason": str(exc)},
        ) from None
