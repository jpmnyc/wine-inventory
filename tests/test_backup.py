import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta

import pytest

from wine import backup
from wine.maintenance import pending_alerts
from wine.models import Varietal

T0 = datetime(2026, 1, 1, 0, 0, 0)


def add_varietal(session, name):
    session.add(Varietal(name=name))
    session.commit()


def files(tmp_path):
    folder = backup.backups_dir(tmp_path)
    return sorted(p.name for p in folder.glob("wine-*.db"))


def test_creates_verified_backup_with_manifest(session, tmp_path):
    add_varietal(session, "Syrah")
    result = backup.run_backup(tmp_path, now=T0)
    assert result.status == "created"
    assert files(tmp_path) == ["wine-20260101-000000.db"]

    manifest = backup.load_manifest(tmp_path)
    (entry,) = manifest["backups"]
    path = backup.backups_dir(tmp_path) / entry["file"]
    assert entry["sha256"] == backup.sha256_file(path)
    assert entry["integrity"] == "ok"
    assert entry["created_at"] == "2026-01-01T00:00:00Z"
    assert backup.integrity_check(path) == "ok"
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT name FROM varietals").fetchall() == [("Syrah",)]
    # self-contained file: no -wal sidecar needed
    assert not path.with_name(path.name + "-wal").exists()


def test_skips_when_nothing_changed(session, tmp_path):
    add_varietal(session, "Syrah")
    assert backup.run_backup(tmp_path, now=T0).status == "created"
    skipped = backup.run_backup(tmp_path, now=T0 + timedelta(hours=1))
    assert skipped.status == "skipped"
    assert skipped.file == "wine-20260101-000000.db"
    assert len(files(tmp_path)) == 1


def test_new_backup_after_change(session, tmp_path):
    add_varietal(session, "Syrah")
    backup.run_backup(tmp_path, now=T0)
    add_varietal(session, "Merlot")
    assert backup.run_backup(tmp_path, now=T0 + timedelta(hours=1)).status == "created"
    assert len(files(tmp_path)) == 2


def test_damaged_copy_discarded_and_alert_queued(session, tmp_path, monkeypatch):
    add_varietal(session, "Syrah")
    monkeypatch.setattr(backup, "integrity_check", lambda path, quick=False: "row 3 missing")
    result = backup.run_backup(tmp_path, now=T0)
    assert result.status == "failed"
    assert files(tmp_path) == []
    assert list(backup.backups_dir(tmp_path).glob(".*part")) == []
    assert backup.load_manifest(tmp_path)["backups"] == []
    (alert,) = pending_alerts(tmp_path)
    assert "integrity" in alert["subject"]
    assert "row 3 missing" in alert["body"]


def test_no_database_yet(tmp_path):
    assert backup.run_backup(tmp_path).status == "no_database"


def test_integrity_check_detects_garbage(tmp_path):
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"this is not sqlite" * 100)
    assert backup.integrity_check(bad) != "ok"


# --- retention -------------------------------------------------------------------------


def entries_every(hours, count, start=T0):
    return [
        {"file": f"b{i}", "created_at": (start + timedelta(hours=hours * i)).isoformat() + "Z"}
        for i in range(count)
    ]


def test_keeps_all_recent_backups():
    entries = entries_every(1, 40)
    assert backup.choose_kept(entries) == {e["file"] for e in entries}


def test_hourly_daily_monthly_retention():
    # One backup per hour for ~400 days.
    entries = entries_every(1, 24 * 400)
    kept = backup.choose_kept(entries)
    newest = sorted(entries, key=lambda e: e["created_at"], reverse=True)
    assert {e["file"] for e in newest[:48]} <= kept
    days = {e["created_at"][:10] for e in entries if e["file"] in kept}
    months = {e["created_at"][:7] for e in entries if e["file"] in kept}
    assert len(days) >= 30
    assert len(months) == 12
    assert len(kept) <= 48 + 30 + 12


def test_pruning_deletes_files(session, tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "KEEP_RECENT", 2)
    monkeypatch.setattr(backup, "KEEP_DAILY", 0)
    monkeypatch.setattr(backup, "KEEP_MONTHLY", 0)
    for i in range(4):
        add_varietal(session, f"Grape {i}")
        backup.run_backup(tmp_path, now=T0 + timedelta(hours=i))
    assert files(tmp_path) == ["wine-20260101-020000.db", "wine-20260101-030000.db"]
    assert [e["file"] for e in backup.load_manifest(tmp_path)["backups"]] == files(tmp_path)


# --- photos ----------------------------------------------------------------------------


def test_photos_hashed_and_forgotten_when_deleted(session, tmp_path):
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    photo = uploads / ("a" * 32 + ".jpg")
    photo.write_bytes(b"jpeg bytes")
    (uploads / "notes.txt").write_text("ignored")
    add_varietal(session, "Syrah")
    backup.run_backup(tmp_path, now=T0)
    photos = backup.load_manifest(tmp_path)["photos"]
    assert set(photos) == {photo.name}
    assert photos[photo.name]["sha256"] == backup.sha256_file(photo)

    photo.unlink()
    backup.run_backup(tmp_path, now=T0 + timedelta(hours=1))  # skipped, but manifest updated
    assert backup.load_manifest(tmp_path)["photos"] == {}


# --- command line ------------------------------------------------------------------------


@pytest.mark.parametrize("runs", [1, 2])
def test_cli(session, tmp_path, runs):
    add_varietal(session, "Syrah")
    env = {"DATA_DIR": str(tmp_path), "PATH": "/usr/bin:/bin"}
    outputs = [
        subprocess.run(
            [sys.executable, "-m", "wine.backup"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        for _ in range(runs)
    ]
    assert outputs[0].startswith("backup: created wine-")
    if runs == 2:
        assert outputs[1].startswith("backup: skipped")
    assert (tmp_path / "logs" / "backup.log").exists()
