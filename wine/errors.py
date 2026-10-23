import logging
from typing import Any

from flask import Flask, jsonify
from werkzeug.exceptions import HTTPException

from wine.exceptions import ConflictError, NotFoundError
from wine.validation import ValidationError

log = logging.getLogger(__name__)


class APIError(Exception):
    """Raise from services/routes to return a structured JSON error."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details or {}


def error_response(status: int, code: str, message: str, details: dict[str, Any] | None = None):
    body = {"error": {"code": code, "message": message, "details": details or {}}}
    return jsonify(body), status


def _code_for(exc: HTTPException) -> str:
    # "Method Not Allowed" -> "method_not_allowed"
    return (exc.name or "error").lower().replace(" ", "_").replace("'", "")


def register_error_handlers(app: Flask) -> None:
    @app.errorhandler(APIError)
    def handle_api_error(exc: APIError):
        return error_response(exc.status, exc.code, exc.message, exc.details)

    @app.errorhandler(ValidationError)
    def handle_validation_error(exc: ValidationError):
        return error_response(
            400, "validation_error", "Invalid input.", {"fields": {exc.field: exc.message}}
        )

    @app.errorhandler(NotFoundError)
    def handle_not_found(exc: NotFoundError):
        return error_response(404, "not_found", str(exc), {"kind": exc.kind, "id": exc.id})

    @app.errorhandler(ConflictError)
    def handle_conflict(exc: ConflictError):
        return error_response(409, "conflict", exc.message, exc.details)

    @app.errorhandler(HTTPException)
    def handle_http_exception(exc: HTTPException):
        response = error_response(exc.code or 500, _code_for(exc), exc.description or "")
        if exc.code == 405 and exc.valid_methods:
            response[0].headers["Allow"] = ", ".join(exc.valid_methods)
        return response

    @app.errorhandler(Exception)
    def handle_unexpected(exc: Exception):
        log.exception("Unhandled exception")
        return error_response(500, "internal_server_error", "An unexpected error occurred.")
