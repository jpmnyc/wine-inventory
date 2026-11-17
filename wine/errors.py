import logging
from typing import Any

from flask import Flask, jsonify, make_response, render_template, request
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


def _is_page() -> bool:
    return not request.path.startswith("/api/")


def page_error(status: int, message: str):
    """Errors on pages are HTML. For an htmx request the message goes to the page's
    #flash area (HX-Retarget) instead of replacing whatever was being updated."""
    if request.headers.get("HX-Request"):
        response = make_response(render_template("_flash.html", message=message), status)
        response.headers["HX-Retarget"] = "#flash"
        response.headers["HX-Reswap"] = "innerHTML"
        return response
    return render_template("error.html", status=status, message=message), status


def _code_for(exc: HTTPException) -> str:
    # "Method Not Allowed" -> "method_not_allowed"
    return (exc.name or "error").lower().replace(" ", "_").replace("'", "")


def register_error_handlers(app: Flask) -> None:
    @app.errorhandler(APIError)
    def handle_api_error(exc: APIError):
        if _is_page():
            return page_error(exc.status, exc.message)
        return error_response(exc.status, exc.code, exc.message, exc.details)

    @app.errorhandler(ValidationError)
    def handle_validation_error(exc: ValidationError):
        if _is_page():
            return page_error(400, f"{exc.field}: {exc.message}")
        return error_response(
            400, "validation_error", "Invalid input.", {"fields": {exc.field: exc.message}}
        )

    @app.errorhandler(NotFoundError)
    def handle_not_found(exc: NotFoundError):
        if _is_page():
            return page_error(404, "That doesn't exist (any more).")
        return error_response(404, "not_found", str(exc), {"kind": exc.kind, "id": exc.id})

    @app.errorhandler(ConflictError)
    def handle_conflict(exc: ConflictError):
        if _is_page():
            return page_error(409, exc.message)
        return error_response(409, "conflict", exc.message, exc.details)

    @app.errorhandler(HTTPException)
    def handle_http_exception(exc: HTTPException):
        if _is_page():
            return page_error(exc.code or 500, exc.description or exc.name or "Error")
        response = error_response(exc.code or 500, _code_for(exc), exc.description or "")
        if exc.code == 405 and exc.valid_methods:
            response[0].headers["Allow"] = ", ".join(exc.valid_methods)
        return response

    @app.errorhandler(Exception)
    def handle_unexpected(exc: Exception):
        log.exception("Unhandled exception")
        if _is_page():
            return page_error(500, "Something went wrong on the server.")
        return error_response(500, "internal_server_error", "An unexpected error occurred.")
