from flask import Blueprint

from wine.auth import public

bp = Blueprint("health", __name__)


@bp.get("/health")
@public
def health():
    return {"status": "ok"}
