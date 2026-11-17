"""How page routes answer: a full page, or (for htmx) just the fragment it swaps.

Every page template extends base.html and includes its fragments as partials
(templates named `_*.html`), so the same partial renders both ways:

    return render("login.html", "_login_form.html", form=...)

An htmx request gets the partial; a normal visit (or a boosted link) gets the
whole page. A form with bad input re-renders its partial with an `errors`
dict, field name → message, status 422 (see `form_errors`).
"""

from typing import Any

from flask import render_template, request

from wine.errors import APIError
from wine.validation import ValidationError


def is_fragment_request() -> bool:
    return bool(request.headers.get("HX-Request")) and not request.headers.get("HX-Boosted")


def render(page: str, partial: str | None = None, status: int = 200, **context: Any):
    template = partial if partial and is_fragment_request() else page
    return render_template(template, **context), status


def form_errors(exc: Exception) -> dict[str, str]:
    """Field → message from a service ValidationError or a parse_form() failure."""
    if isinstance(exc, ValidationError):
        return {exc.field: exc.message}
    if isinstance(exc, APIError) and exc.code == "validation_error":
        return dict(exc.details.get("fields", {}))
    raise exc


def render_form_errors(partial: str, exc: Exception, **context: Any):
    """Re-render a form partial with its field errors (htmx swaps it in place)."""
    return render_template(partial, errors=form_errors(exc), **context), 422
