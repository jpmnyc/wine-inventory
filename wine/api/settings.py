from flask import Blueprint, current_app

from wine.api.common import parse_body
from wine.db import get_session
from wine.errors import APIError
from wine.mail import MailError, MailNotConfigured, mail_configured, send_email
from wine.schemas import RequestModel
from wine.security import limiter
from wine.services.settings import get_settings, settings_dict, update_settings

bp = Blueprint("settings", __name__, url_prefix="/settings")


class SettingsUpdateIn(RequestModel):
    alert_email: str | None = None
    drink_soon_years: int | None = None
    weekly_digest_enabled: bool | None = None
    digest_when_empty: bool | None = None


def _out(settings) -> dict:
    return {**settings_dict(settings), "mail_configured": mail_configured(current_app.config)}


@bp.get("")
def read_settings():
    return _out(get_settings(get_session()))


@bp.patch("")
def patch_settings():
    body = parse_body(SettingsUpdateIn)
    return _out(update_settings(get_session(), body.model_dump(exclude_unset=True)))


def send_test_email() -> str:
    """Email the alert address; returns it. Shared with the Settings page."""
    settings = get_settings(get_session())
    if not settings.alert_email:
        raise APIError(
            400,
            "validation_error",
            "Set an alert email address first.",
            {"fields": {"alert_email": "is not set"}},
        )
    try:
        send_email(
            current_app.config,
            settings.alert_email,
            "Wine inventory: test email",
            "This is a test message from your wine inventory. Alerts will arrive like this.",
        )
    except MailNotConfigured as exc:
        raise APIError(503, "mail_not_configured", str(exc)) from None
    except MailError as exc:
        raise APIError(
            502, "mail_failed", "The mail server refused or was unreachable.", {"reason": str(exc)}
        ) from None
    return settings.alert_email


@bp.post("/test-email")
@limiter.limit("5 per minute")
def test_email():
    return {"sent_to": send_test_email()}
