"""User-editable settings stored as key/value rows, with typed defaults."""

import re
from dataclasses import asdict, dataclass, fields
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from wine.models import Setting
from wine.services.drink_window import DEFAULT_SOON_YEARS
from wine.validation import ValidationError

# Deliberately loose: one @, a dot in the domain, no spaces. The test-email
# button is the real check.
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@dataclass(frozen=True)
class Settings:
    alert_email: str | None = None
    # "Drink soon" = window closes within this many years (0 = this year only).
    drink_soon_years: int = DEFAULT_SOON_YEARS
    weekly_digest_enabled: bool = True
    # Send the weekly email even when there's nothing to report (a heartbeat).
    digest_when_empty: bool = False


KEYS = frozenset(f.name for f in fields(Settings))


def _validate(name: str, value: Any) -> Any:
    if name == "alert_email":
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValidationError(name, "must be a string")
        value = value.strip()
        if not value:
            return None
        if len(value) > 254 or not _EMAIL_RE.fullmatch(value):
            raise ValidationError(name, "must be an email address")
        return value
    if name == "drink_soon_years":
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 10:
            raise ValidationError(name, "must be a whole number from 0 to 10")
        return value
    if name in ("weekly_digest_enabled", "digest_when_empty"):
        if not isinstance(value, bool):
            raise ValidationError(name, "must be true or false")
        return value
    raise ValidationError(name, "is not a setting")


def get_settings(session: Session) -> Settings:
    stored = {row.key: row.value for row in session.scalars(select(Setting))}
    defaults = Settings()
    values = {}
    for name in KEYS:
        if name in stored:
            try:
                values[name] = _validate(name, stored[name])
                continue
            except ValidationError:
                pass  # a bad stored value falls back to the default
        values[name] = getattr(defaults, name)
    return Settings(**values)


def update_settings(session: Session, changes: dict[str, Any]) -> Settings:
    cleaned = {name: _validate(name, value) for name, value in changes.items()}
    for name, value in cleaned.items():
        row = session.get(Setting, name)
        if row is None:
            session.add(Setting(key=name, value=value))
        else:
            row.value = value
    session.commit()
    return get_settings(session)


def settings_dict(settings: Settings) -> dict[str, Any]:
    return asdict(settings)
