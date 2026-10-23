"""Domain errors raised by services (no Flask dependency).

wine/errors.py maps each to an HTTP status: NotFoundError -> 404,
ConflictError -> 409, wine.validation.ValidationError -> 400.
"""

from typing import Any


class NotFoundError(LookupError):
    def __init__(self, kind: str, id_: int) -> None:
        super().__init__(f"{kind} {id_} not found")
        self.kind = kind
        self.id = id_


class ConflictError(Exception):
    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}
