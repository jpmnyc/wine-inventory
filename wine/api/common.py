"""Shared helpers for API routes: body parsing, pagination, list responses."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import pydantic
from flask import request

from wine.errors import APIError

DEFAULT_LIMIT = 50
MAX_LIMIT = 200


def _field_errors(exc: pydantic.ValidationError) -> dict[str, str]:
    fields: dict[str, str] = {}
    for err in exc.errors(include_url=False):
        loc = ".".join(str(part) for part in err["loc"]) or "body"
        fields.setdefault(loc, err["msg"])
    return fields


def validation_failed(fields: dict[str, str]) -> APIError:
    return APIError(400, "validation_error", "Invalid input.", {"fields": fields})


def parse_body[M: pydantic.BaseModel](model: type[M]) -> M:
    """Validate the JSON request body against `model`; 400 with per-field messages."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise validation_failed({"body": "must be a JSON object"})
    try:
        # From the raw JSON (not the parsed dict) so strict mode still accepts
        # ISO date strings — see RequestModel.
        return model.model_validate_json(request.get_data())
    except pydantic.ValidationError as exc:
        raise validation_failed(_field_errors(exc)) from None


def parse_form[M: pydantic.BaseModel](model: type[M]) -> M:
    """Validate multipart form fields against `model`; empty fields count as absent."""
    data = {k: v for k, v in request.form.to_dict().items() if v.strip() != ""}
    try:
        return model.model_validate(data)
    except pydantic.ValidationError as exc:
        raise validation_failed(_field_errors(exc)) from None


def parse_query[M: pydantic.BaseModel](model: type[M]) -> M:
    """Validate query-string args against `model`; 400 with per-parameter messages."""
    try:
        return model.model_validate(request.args.to_dict())
    except pydantic.ValidationError as exc:
        raise validation_failed(_field_errors(exc)) from None


@dataclass(frozen=True)
class Page:
    limit: int
    offset: int


def _int_arg(name: str, default: int, lo: int, hi: int) -> int:
    raw = request.args.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        raise validation_failed({name: "must be an integer"}) from None
    if not lo <= value <= hi:
        raise validation_failed({name: f"must be between {lo} and {hi}"})
    return value


def page_args() -> Page:
    return Page(
        limit=_int_arg("limit", DEFAULT_LIMIT, 1, MAX_LIMIT),
        offset=_int_arg("offset", 0, 0, 10**9),
    )


def list_response(items: Sequence[Any], total: int, page: Page) -> dict[str, Any]:
    return {"items": list(items), "total": total, "limit": page.limit, "offset": page.offset}
