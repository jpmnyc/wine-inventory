"""Text matching helpers shared by list endpoints."""

from sqlalchemy import ColumnElement, func, or_

from wine.db import fold


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def like_pattern(text: str) -> str:
    """A LIKE pattern for "contains `text`", folded, with wildcards made literal."""
    return f"%{_escape_like(fold(text.strip()))}%"


def contains(columns: list, q: str) -> ColumnElement[bool]:
    """Any of `columns` contains `q`, ignoring case and accents; wildcards literal."""
    pattern = like_pattern(q)
    return or_(*(func.fold(col).like(pattern, escape="\\") for col in columns))


def equals_folded(column, value: str) -> ColumnElement[bool]:
    return func.fold(column) == fold(value.strip())
