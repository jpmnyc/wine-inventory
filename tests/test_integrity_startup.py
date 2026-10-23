import json
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta

from wine import backup, integrity
from wine.db import db_path
from wine.maintenance import pending_alerts
from wine.models import Varietal

T0 = datetime(2026, 3, 1, 12, 0, 0)


def add(session, name):
    session.add(Varietal(name=name))
    session.commit()


def names_in(path):
    with sqlite3.connect(path) as conn:
        return [r[0] for r in conn.execute("SELECT name FROM varietals ORDER BY id")]


def make_two_backups(session, tmp_path):
    add(session, "Syrah")
    backup.run_backup(tmp_path, now=T0)
    add(session, "Merlot")
    backup.run_backup(tmp_path, now=T0 + timedelta(hours=1))
    add(session, "Gamay")  # after the last backup: will be lost on restore
    session.close()


def corrupt(path):
    data = bytearray(path.read_bytes())
    data[100:4096] = b"\xde\xad\xbe\xef" * ((4096 - 100) // 4)
    path.write_bytes(bytes(data))


def test_healthy_database_ok(session, tmp_path):
    add(session, "Syrah")
    assert integrity.run_startup(tmp_path).status == "ok"
    assert pending_alerts(tmp_path) == []


def test_fresh_install(tmp_path):
    assert integrity.run_startup(tmp_path).status == "fresh"


def test_garbage_database_restored_from_latest_good_backup(migrated_app, session, tmp_path):
    make_two_backups(session, tmp_path)
    migrated_app.extensions["db_engine"].dispose()  # app "stopped"
    db = db_path(tmp_path)
    db.write_bytes(b"garbage" * 5000)

    result = integrity.run_startup(tmp_path, now=T0 + timedelta(hours=5))
    assert result.status == "restored"
    assert result.restored_from == "wine-20260301-130000.db"
    assert names_in(db) == ["Syrah", "Merlot"]  # Gamay (post-backup) lost, as expected
    assert integrity.check_live_database(db) == "ok"

    kept = sorted(p.name for p in tmp_path.glob("wine.db.corrupt-*"))
    assert kept and kept[0] == "wine.db.corrupt-20260301-170000"
    (alert,) = pending_alerts(tmp_path)
    assert "restored" in alert["subject"]
    assert "2026-03-01T13:00:00Z" in alert["body"]


def test_page_level_corruption_detected(migrated_app, session, tmp_path):
    make_two_backups(session, tmp_path)
    migrated_app.extensions["db_engine"].dispose()
    corrupt(db_path(tmp_path))
    assert integrity.run_startup(tmp_path).status == "restored"


def test_skips_backup_whose_hash_no_longer_matches(migrated_app, session, tmp_path):
    make_two_backups(session, tmp_path)
    migrated_app.extensions["db_engine"].dispose()
    newest = backup.backups_dir(tmp_path) / "wine-20260301-130000.db"
    newest.write_bytes(newest.read_bytes() + b"bitrot")
    db_path(tmp_path).write_bytes(b"garbage" * 5000)

    result = integrity.run_startup(tmp_path)
    assert result.restored_from == "wine-20260301-120000.db"
    assert names_in(db_path(tmp_path)) == ["Syrah"]


def test_missing_database_with_backups_is_restored(migrated_app, session, tmp_path):
    make_two_backups(session, tmp_path)
    migrated_app.extensions["db_engine"].dispose()
    for suffix in ("", "-wal", "-shm"):
        db_path(tmp_path).with_name("wine.db" + suffix).unlink(missing_ok=True)
    result = integrity.run_startup(tmp_path)
    assert result.status == "restored"
    assert "missing" in result.detail


def test_nothing_restorable_fails_and_blocks_later_starts(migrated_app, session, tmp_path):
    make_two_backups(session, tmp_path)
    migrated_app.extensions["db_engine"].dispose()
    for f in backup.backups_dir(tmp_path).glob("wine-*.db"):
        f.write_bytes(b"also garbage")
    db_path(tmp_path).write_bytes(b"garbage" * 5000)

    assert integrity.run_startup(tmp_path).status == "failed"
    assert integrity.marker_path(tmp_path).exists()
    assert not db_path(tmp_path).exists()  # bad file moved aside, not left in place
    assert "NO usable backup" in pending_alerts(tmp_path)[0]["subject"]

    # Next start must not treat the missing DB as a fresh install.
    again = integrity.run_startup(tmp_path)
    assert again.status == "blocked"
    assert "RESTORE_FAILED" in again.detail


def test_cli_exit_codes(migrated_app, session, tmp_path):
    env = {"DATA_DIR": str(tmp_path), "PATH": "/usr/bin:/bin"}

    def run():
        return subprocess.run(
            [sys.executable, "-m", "wine.integrity", "startup"],
            env=env,
            capture_output=True,
            text=True,
        )

    add(session, "Syrah")
    ok = run()
    assert ok.returncode == 0 and "ok" in ok.stdout

    migrated_app.extensions["db_engine"].dispose()
    session.close()
    db_path(tmp_path).write_bytes(b"garbage" * 5000)
    bad = run()
    assert bad.returncode == 1 and "failed" in bad.stdout  # no backups were ever taken
    assert run().returncode == 1  # blocked
    assert json.loads((tmp_path / "logs" / "pending-alerts.jsonl").read_text().splitlines()[0])


def test_cli_usage():
    result = subprocess.run(
        [sys.executable, "-m", "wine.integrity", "nope"], capture_output=True, text=True
    )
    assert result.returncode == 2
