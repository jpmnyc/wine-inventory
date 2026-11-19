import subprocess
import sys
from datetime import date

import pytest

from wine import alerts
from wine.db import db_path
from wine.maintenance import pending_alerts, queue_alert
from wine.models import BottleLot, Setting, StorageUnit, Wine

TODAY = date(2026, 10, 22)
Y = TODAY.year


@pytest.fixture
def config(app, smtp):
    return app.config


@pytest.fixture
def cellar(session):
    fridge = StorageUnit(name="SubZero")
    session.add(fridge)
    wines = [
        ("Jamet", "Côte-Rôtie", 2015, Y + 1, 3),
        ("Dauvissat", "Les Clos", 2012, Y - 1, 2),
        ("Montrose", None, 2010, Y + 20, 6),  # ready, not mentioned
        ("Finished", None, 2005, Y - 4, 0),  # past but none left: not mentioned
    ]
    for producer, name, vintage, drink_to, qty in wines:
        w = Wine(
            country="France",
            producer=producer,
            wine_name=name,
            vintage=vintage,
            wine_type="red",
            drink_to_year=drink_to,
        )
        session.add(w)
        session.flush()
        session.add(BottleLot(wine_id=w.id, quantity=qty, storage_unit=fridge, rack_number="2"))
    session.add(Setting(key="alert_email", value="me@example.com"))
    session.commit()


def only_email(smtp):
    (sent,) = smtp.sent
    return sent["msg"]["To"], sent["msg"]["Subject"], sent["msg"].get_content()


def test_weekly_digest_content(cellar, config, smtp, tmp_path):
    result = alerts.run_weekly(tmp_path, config, today=TODAY)
    assert result.status == "sent"
    to, subject, body = only_email(smtp)
    assert to == "me@example.com"
    assert subject == "Wine inventory weekly: 1 to drink soon, 1 past window"
    assert "Drink soon (1)" in body
    assert "- Jamet Côte-Rôtie 2015 — drink by 2027 — 3 bottles (SubZero rack 2: 3)" in body
    assert "Past their drinking window (1)" in body
    assert "- Dauvissat Les Clos 2012 — drink by 2025 — 2 bottles" in body
    assert "Montrose" not in body and "Finished" not in body
    assert "Integrity check: OK" in body


def test_nothing_to_report_sends_nothing(session, config, smtp, tmp_path):
    session.add(Setting(key="alert_email", value="me@example.com"))
    session.commit()
    assert alerts.run_weekly(tmp_path, config, today=TODAY).status == "nothing_to_send"
    assert smtp.sent == []


def test_digest_when_empty_sends_heartbeat(session, config, smtp, tmp_path):
    session.add_all(
        [
            Setting(key="alert_email", value="me@example.com"),
            Setting(key="digest_when_empty", value=True),
        ]
    )
    session.commit()
    assert alerts.run_weekly(tmp_path, config, today=TODAY).status == "sent"
    _, subject, body = only_email(smtp)
    assert subject == "Wine inventory weekly: 0 to drink soon, 0 past window"
    assert "Nothing needs drinking soon." in body


def test_integrity_problem_flagged(cellar, config, smtp, tmp_path):
    (tmp_path / "uploads").mkdir()
    from wine import backup

    (tmp_path / "uploads" / ("e" * 32 + ".jpg")).write_bytes(b"x")
    backup.run_backup(tmp_path)
    (tmp_path / "uploads" / ("e" * 32 + ".jpg")).unlink()
    alerts.run_weekly(tmp_path, config, today=TODAY)
    _, subject, body = only_email(smtp)
    assert "INTEGRITY PROBLEMS" in subject
    assert "PROBLEM: photo eeeeeeee" in body


def test_pending_alerts_included_then_cleared(cellar, config, smtp, tmp_path):
    queue_alert(tmp_path, "Wine inventory: database restored from backup", "Restored wine-x.db")
    alerts.run_weekly(tmp_path, config, today=TODAY)
    _, subject, body = only_email(smtp)
    assert subject.endswith("; 1 alert")
    assert "* Wine inventory: database restored from backup" in body
    assert "Restored wine-x.db" in body
    assert pending_alerts(tmp_path) == []


def test_failed_send_keeps_pending_alerts(cellar, config, smtp, tmp_path):
    import smtplib

    smtp.fail_with = smtplib.SMTPServerDisconnected("gone")
    queue_alert(tmp_path, "Something", "body")
    assert alerts.run_weekly(tmp_path, config, today=TODAY).status == "failed"
    assert len(pending_alerts(tmp_path)) == 1


def test_disabled_digest_still_sends_alerts(cellar, session, config, smtp, tmp_path):
    session.add(Setting(key="weekly_digest_enabled", value=False))
    session.commit()
    assert alerts.run_weekly(tmp_path, config, today=TODAY).status == "nothing_to_send"
    queue_alert(tmp_path, "Backup failed", "disk full")
    assert alerts.run_weekly(tmp_path, config, today=TODAY).status == "sent"
    _, subject, body = only_email(smtp)
    assert "Drink soon" not in body and "Jamet" not in body
    assert "Backup failed" in body
    assert subject == "Wine inventory weekly: 1 alert"


def test_damaged_db_uses_env_address(migrated_app, session, config, smtp, tmp_path):
    session.close()
    migrated_app.extensions["db_engine"].dispose()
    db_path(tmp_path).write_bytes(b"garbage" * 1000)
    config["ALERT_EMAIL"] = "fallback@example.com"
    assert alerts.run_weekly(tmp_path, config, today=TODAY).status == "sent"
    to, subject, body = only_email(smtp)
    assert to == "fallback@example.com"
    assert "INTEGRITY PROBLEMS" in subject
    assert "could not be opened" in body


def test_no_recipient(migrated_app, config, smtp, tmp_path):
    queue_alert(tmp_path, "x", "y")
    assert alerts.run_weekly(tmp_path, config, today=TODAY).status == "no_recipient"
    assert len(pending_alerts(tmp_path)) == 1


def test_mail_not_configured(cellar, app, tmp_path):
    app.config["SMTP_HOST"] = None
    queue_alert(tmp_path, "x", "y")
    assert alerts.run_weekly(tmp_path, app.config, today=TODAY).status == "mail_not_configured"
    assert len(pending_alerts(tmp_path)) == 1


# --- send-pending ------------------------------------------------------------------


def test_send_pending(cellar, config, smtp, tmp_path):
    assert alerts.run_send_pending(tmp_path, config).status == "nothing_to_send"
    queue_alert(tmp_path, "Wine inventory: database restored from backup", "Restored wine-x.db")
    assert alerts.run_send_pending(tmp_path, config).status == "sent"
    _, subject, body = only_email(smtp)
    assert subject == "Wine inventory: database restored from backup"
    assert "Restored wine-x.db" in body
    assert "Jamet" not in body  # alerts only, no digest
    assert pending_alerts(tmp_path) == []


def test_send_pending_groups_several(cellar, config, smtp, tmp_path):
    queue_alert(tmp_path, "A", "a")
    queue_alert(tmp_path, "B", "b")
    alerts.run_send_pending(tmp_path, config)
    assert only_email(smtp)[1] == "Wine inventory: 2 alerts"


# --- command line ----------------------------------------------------------------------


def test_cli_exit_codes(cellar, tmp_path):
    env = {"DATA_DIR": str(tmp_path), "PATH": "/usr/bin:/bin"}

    def run(*args):
        return subprocess.run(
            [sys.executable, "-m", "wine.alerts", *args], env=env, capture_output=True, text=True
        )

    assert run("send-pending").returncode == 0  # nothing queued
    weekly = run("weekly")  # has news, but no SMTP configured in this env
    assert weekly.returncode == 1 and "mail_not_configured" in weekly.stdout
    assert run("bogus").returncode == 2
