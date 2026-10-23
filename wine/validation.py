"""Validation errors raised by models and services (no Flask dependency).

The API layer turns these into 400 responses with the offending field.
"""

from datetime import date


class ValidationError(ValueError):
    def __init__(self, field: str, message: str) -> None:
        super().__init__(f"{field}: {message}")
        self.field = field
        self.message = message


def clean_text(
    value: str | None, field: str, *, max_len: int, required: bool = False
) -> str | None:
    """Trim and collapse whitespace. Empty optional values become None."""
    if value is None:
        if required:
            raise ValidationError(field, "is required")
        return None
    if not isinstance(value, str):
        raise ValidationError(field, "must be a string")
    cleaned = " ".join(value.split())
    if not cleaned:
        if required:
            raise ValidationError(field, "must not be blank")
        return None
    if len(cleaned) > max_len:
        raise ValidationError(field, f"must be at most {max_len} characters")
    return cleaned


def clean_notes(value: str | None, field: str) -> str | None:
    """Free text: strip outer whitespace only (keep line breaks). Empty becomes None."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValidationError(field, "must be a string")
    return value.strip() or None


def check_int_range(value: int | None, field: str, lo: int, hi: int) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(field, "must be an integer")
    if not lo <= value <= hi:
        raise ValidationError(field, f"must be between {lo} and {hi}")
    return value


def next_year() -> int:
    return date.today().year + 1
