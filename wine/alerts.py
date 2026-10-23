"""Alert emails: `python -m wine.alerts weekly|send-pending`.

weekly (DSM Task Scheduler, once a week): drink-soon and past-window wines,
the integrity report (task 6.3), and any queued alerts — in one email. Skipped
when there's nothing to report, unless the digest_when_empty setting is on.
Turning the digest off never silences integrity problems or queued alerts.

send-pending (after the startup check and each hourly backup): email queued
alerts (e.g. "database restored from backup") right away.

Queued alerts are cleared only after a successful send.
"""

import sys
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from wine.db import db_path, make_engine
from wine.integrity import check_live_database, run_verify
from wine.mail import MailError, MailNotConfigured, send_email
from wine.maintenance import clear_alerts, data_dir_from_env, file_logger, pending_alerts
from wine.services.drink_window import DrinkStatus
from wine.services.inventory import WineFilters, search_wines
from wine.services.settings import Settings, get_settings

MAX_LISTED = 200


@dataclass
class Digest:
    subject: str
    body: str
    has_news: bool  # anything worth emailing about


@dataclass
class RunResult:
    status: str  # sent | nothing_to_send | no_recipient | mail_not_configured | failed
    detail: str = ""


def _open_session(data_dir: Path) -> Session | None:
    """A session on the live DB, or None if it's missing or damaged."""
    db = db_path(data_dir)
    if not db.exists() or check_live_database(db) != "ok":
        return None
    return Session(make_engine(db))


def _settings(session: Session | None) -> Settings:
    if session is None:
        return Settings()
    try:
        return get_settings(session)
    except Exception:  # e.g. table missing before the first migration
        return Settings()


def _recipient(settings: Settings, config: Mapping[str, Any]) -> str | None:
    return settings.alert_email or config.get("ALERT_EMAIL")


def _describe(item: dict[str, Any]) -> str:
    name = " ".join(
        str(part) for part in (item["producer"], item["wine_name"], item["vintage"] or "NV") if part
    )
    window = ""
    if item["drink_to_year"]:
        window = f" — drink by {item['drink_to_year']}"
    where = ", ".join(
        (loc["storage_unit"].name if loc["storage_unit"] else "unassigned")
        + (f" rack {loc['rack_number']}" if loc["rack_number"] else "")
        + f": {loc['quantity']}"
        for loc in item["locations"]
    )
    bottles = item["bottles_on_hand"]
    return f"- {name}{window} — {bottles} bottle{'s' if bottles != 1 else ''}" + (
        f" ({where})" if where else ""
    )


def _wine_section(title: str, items: list[dict[str, Any]], total: int) -> list[str]:
    lines = [f"{title} ({total})", ""]
    lines += [_describe(i) for i in items]
    if total > len(items):
        lines.append(f"... and {total - len(items)} more")
    return lines + [""]


def _alert_section(alerts: list[dict[str, str]]) -> list[str]:
    lines = [f"Alerts ({len(alerts)})", ""]
    for a in alerts:
        lines += [f"* {a['subject']}" + (f" [{a['at']}]" if a.get("at") else ""), a["body"], ""]
    return lines


def build_weekly(
    session: Session | None, data_dir: Path, today: date, settings: Settings
) -> Digest:
    alerts = pending_alerts(data_dir)
    report = run_verify(data_dir)
    sections: list[str] = []
    soon_total = past_total = 0

    if session is None:
        sections += ["The database could not be opened; drink-window lists are unavailable.", ""]
    elif settings.weekly_digest_enabled:
        common = {"limit": MAX_LISTED, "today": today, "soon_years": settings.drink_soon_years}
        soon, soon_total = search_wines(
            session,
            WineFilters(drink_statuses=[DrinkStatus.DRINK_SOON]),
            sort="drink_to",
            **common,
        )
        past, past_total = search_wines(
            session, WineFilters(drink_statuses=[DrinkStatus.PAST]), sort="drink_to", **common
        )
        if soon_total:
            sections += _wine_section("Drink soon", soon, soon_total)
        if past_total:
            sections += _wine_section("Past their drinking window", past, past_total)
        if not (soon_total or past_total):
            sections += ["Nothing needs drinking soon.", ""]

    if alerts:
        sections += _alert_section(alerts)
    sections += [report.to_text(), ""]

    problems = bool(alerts) or not report.ok or session is None
    wine_news = settings.weekly_digest_enabled and bool(soon_total or past_total)
    has_news = (
        problems or wine_news or (settings.weekly_digest_enabled and settings.digest_when_empty)
    )

    parts = []
    if settings.weekly_digest_enabled and session is not None:
        parts.append(f"{soon_total} to drink soon, {past_total} past window")
    if not report.ok or session is None:
        parts.append("INTEGRITY PROBLEMS")
    if alerts:
        parts.append(f"{len(alerts)} alert{'s' if len(alerts) != 1 else ''}")
    subject = "Wine inventory weekly: " + ("; ".join(parts) if parts else "all good")
    return Digest(subject=subject, body="\n".join(sections).rstrip() + "\n", has_news=has_news)


def _send(
    data_dir: Path, config: Mapping[str, Any], to: str | None, subject: str, body: str
) -> RunResult:
    log = file_logger(data_dir, "alerts")
    if not to:
        log.error("No alert address (settings or ALERT_EMAIL); not sent: %s", subject)
        return RunResult("no_recipient")
    try:
        send_email(config, to, subject, body)
    except MailNotConfigured as exc:
        log.error("Mail not configured; not sent: %s", subject)
        return RunResult("mail_not_configured", str(exc))
    except MailError as exc:
        log.error("Sending failed (%s): %s", exc, subject)
        return RunResult("failed", str(exc))
    log.info("Sent to %s: %s", to, subject)
    return RunResult("sent")


def run_weekly(data_dir: Path, config: Mapping[str, Any], today: date | None = None) -> RunResult:
    data_dir = Path(data_dir)
    session = _open_session(data_dir)
    try:
        settings = _settings(session)
        digest = build_weekly(session, data_dir, today or date.today(), settings)
    finally:
        if session is not None:
            session.close()
            session.get_bind().dispose()
    if not digest.has_news:
        file_logger(data_dir, "alerts").info("weekly: nothing to report; no email")
        return RunResult("nothing_to_send")
    result = _send(data_dir, config, _recipient(settings, config), digest.subject, digest.body)
    if result.status == "sent":
        clear_alerts(data_dir)  # they were included in this email
    return result


def run_send_pending(data_dir: Path, config: Mapping[str, Any]) -> RunResult:
    data_dir = Path(data_dir)
    alerts = pending_alerts(data_dir)
    if not alerts:
        return RunResult("nothing_to_send")
    session = _open_session(data_dir)
    try:
        settings = _settings(session)
    finally:
        if session is not None:
            session.close()
            session.get_bind().dispose()
    subject = alerts[0]["subject"] if len(alerts) == 1 else f"Wine inventory: {len(alerts)} alerts"
    body = "\n".join(_alert_section(alerts)).rstrip() + "\n"
    result = _send(data_dir, config, _recipient(settings, config), subject, body)
    if result.status == "sent":
        clear_alerts(data_dir)
    return result


def main(argv: list[str]) -> int:
    from wine.config import load_config

    command = argv[1] if len(argv) > 1 else ""
    config = load_config()
    data_dir = data_dir_from_env()
    if command == "weekly":
        result = run_weekly(data_dir, config)
    elif command == "send-pending":
        result = run_send_pending(data_dir, config)
    else:
        print("usage: python -m wine.alerts weekly|send-pending", file=sys.stderr)
        return 2
    print(f"alerts {command}: {result.status}" + (f" — {result.detail}" if result.detail else ""))
    return 0 if result.status in ("sent", "nothing_to_send") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
