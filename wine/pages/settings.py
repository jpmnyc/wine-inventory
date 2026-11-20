"""Settings (`/settings`): alert email and digest options, test email, backup
download, and links to the storage-unit and grape lists (wine/pages/reference.py).
"""

from datetime import UTC, datetime

from flask import current_app, render_template, request

from wine.api.settings import send_test_email
from wine.backup import load_manifest
from wine.db import get_session
from wine.mail import mail_configured
from wine.pages import bp
from wine.pages.common import render
from wine.pages.wine_form import _model_error
from wine.security import limiter
from wine.services.settings import get_settings, settings_dict, update_settings
from wine.validation import ValidationError


def _latest_backup() -> tuple[datetime | None, int]:
    """When the newest kept backup was made (naive UTC, like stored times), and how
    many are kept."""
    try:
        backups = load_manifest(current_app.config["DATA_DIR"])["backups"]
    except (OSError, ValueError, KeyError):  # unreadable manifest: just don't say
        return None, 0
    if not backups:
        return None, 0
    made = datetime.fromisoformat(backups[-1]["created_at"])
    return made.astimezone(UTC).replace(tzinfo=None), len(backups)


def _values(settings) -> dict[str, str | bool]:
    values = settings_dict(settings)
    values["alert_email"] = values["alert_email"] or ""
    values["drink_soon_years"] = str(values["drink_soon_years"])
    return values


def _form(status: int = 200, **context):
    return render_template(
        "_settings_form.html", mail_configured=mail_configured(current_app.config), **context
    ), status


@bp.get("/settings")
def settings():
    latest, kept = _latest_backup()
    return render(
        "settings.html",
        active="settings",
        title="Settings",
        values=_values(get_settings(get_session())),
        errors={},
        mail_configured=mail_configured(current_app.config),
        latest_backup=latest,
        backups_kept=kept,
    )


@bp.put("/settings")
def save_settings():
    form = request.form
    errors = {}
    years = form.get("drink_soon_years", "").strip()
    if not years.isdigit():
        errors["drink_soon_years"] = "Enter a whole number from 0 to 10."
    values = {
        "alert_email": form.get("alert_email", "").strip(),
        "drink_soon_years": years,
        "weekly_digest_enabled": "weekly_digest_enabled" in form,
        "digest_when_empty": "digest_when_empty" in form,
    }
    if errors:
        return _form(422, values=values, errors=errors)
    try:
        saved = update_settings(get_session(), {**values, "drink_soon_years": int(years)})
    except ValidationError as exc:
        get_session().rollback()
        return _form(422, values=values, errors=_model_error(exc))
    return _form(values=_values(saved), errors={}, saved=True)


@bp.post("/settings/test-email")
@limiter.limit("5 per minute")
def settings_test_email():
    """Sent or not, the answer goes to the page's message area."""
    sent_to = send_test_email()
    body = render_template("_flash.html", message=f"Sent a test email to {sent_to}.", ok=True)
    return body, 200, {"HX-Retarget": "#flash", "HX-Reswap": "innerHTML"}
