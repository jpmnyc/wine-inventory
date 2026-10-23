from flask import Blueprint, request

from wine.api.common import validation_failed
from wine.auth import is_authenticated, log_in, log_out, public
from wine.security import login_rate_limit

bp = Blueprint("auth", __name__, url_prefix="/auth")


@bp.post("/login")
@public
@login_rate_limit
def login():
    body = request.get_json(silent=True)
    password = body.get("password") if isinstance(body, dict) else None
    if not isinstance(password, str) or not password:
        raise validation_failed({"password": "a non-empty string is required"})
    log_in(password)
    return {"authenticated": True}


@bp.post("/logout")
@public
def logout():
    log_out()
    return {"authenticated": False}


@bp.get("/me")
@public
def me():
    return {"authenticated": is_authenticated()}
