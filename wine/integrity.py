"""Database integrity checks: `python -m wine.integrity startup|verify`.

verify (weekly, with the alert digest): re-hash every backup and photo against
the manifest, integrity_check the newest backup, quick_check the live DB, and
confirm every photo the DB references exists. Catches bit rot in backups
before they're needed.

startup (container entrypoint, before migrations and gunicorn):
  quick_check the live DB. If it's damaged — or missing while backups exist —
  move the bad files aside (never delete), restore the newest backup whose
  SHA-256 matches the manifest and that passes integrity_check, and queue an
  alert saying what was restored. If nothing is restorable, write a
  RESTORE_FAILED marker and exit non-zero; later starts refuse until a person
  removes it (otherwise the next start would quietly create an empty DB).
"""

import os
import shutil
import sqlite3
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from wine.backup import backups_dir, integrity_check, load_manifest, sha256_file
from wine.db import db_path
from wine.maintenance import data_dir_from_env, file_logger, iso_z, queue_alert, utcnow

MARKER = "RESTORE_FAILED"
SIDE_FILES = ("", "-wal", "-shm")


@dataclass
class StartupResult:
    status: str  # ok | fresh | restored | failed | blocked
    detail: str = ""
    restored_from: str | None = None


def marker_path(data_dir: Path) -> Path:
    return Path(data_dir) / MARKER


def check_live_database(path: Path) -> str:
    """quick_check with a normal connection (WAL needs write access to -shm)."""
    try:
        conn = sqlite3.connect(path, timeout=30)
        try:
            rows = conn.execute("PRAGMA quick_check").fetchall()
        finally:
            conn.close()
    except sqlite3.DatabaseError as exc:
        return str(exc)
    result = "; ".join(str(r[0]) for r in rows)
    return "ok" if result == "ok" else result


def _move_aside(db: Path, stamp: str) -> list[str]:
    moved = []
    for suffix in SIDE_FILES:
        f = db.with_name(db.name + suffix)
        if f.exists():
            target = f.with_name(f"{db.name}.corrupt-{stamp}{suffix}")
            os.replace(f, target)
            moved.append(target.name)
    return moved


def find_restorable(data_dir: Path) -> tuple[dict, Path] | None:
    """Newest backup whose hash matches the manifest and that passes integrity_check."""
    folder = backups_dir(data_dir)
    try:
        entries = load_manifest(data_dir)["backups"]
    except (OSError, ValueError, KeyError):
        return None
    for entry in sorted(entries, key=lambda e: e["created_at"], reverse=True):
        path = folder / entry["file"]
        if not path.exists() or sha256_file(path) != entry["sha256"]:
            continue
        if integrity_check(path) != "ok":
            continue
        return entry, path
    return None


def _restore(source: Path, db: Path) -> None:
    tmp = db.with_name(db.name + ".restoring")
    shutil.copyfile(source, tmp)
    with tmp.open("rb+") as f:
        os.fsync(f.fileno())
    os.replace(tmp, db)


def run_startup(data_dir: Path, now: datetime | None = None) -> StartupResult:
    data_dir = Path(data_dir)
    log = file_logger(data_dir, "integrity")
    now = now or utcnow()
    db = db_path(data_dir)

    if marker_path(data_dir).exists():
        msg = (
            f"{MARKER} marker present: an earlier start found the database damaged with no "
            "usable backup. Restore manually (see DEPLOY.md), then delete the marker."
        )
        log.error(msg)
        return StartupResult("blocked", msg)

    if db.exists():
        check = check_live_database(db)
        if check == "ok":
            log.info("startup: quick_check ok")
            return StartupResult("ok")
        problem = f"quick_check failed: {check}"
    else:
        if not load_manifest(data_dir)["backups"]:
            log.info("startup: no database and no backups — fresh install")
            return StartupResult("fresh")
        problem = "database file is missing but backups exist"

    stamp = f"{now:%Y%m%d-%H%M%S}"
    log.error("startup: %s", problem)
    moved = _move_aside(db, stamp)
    if moved:
        log.error("startup: moved aside %s", ", ".join(moved))

    found = find_restorable(data_dir)
    if found is None:
        marker_path(data_dir).write_text(f"{iso_z(now)} {problem}\n", encoding="utf-8")
        log.error("startup: no restorable backup; wrote %s and refusing to start", MARKER)
        queue_alert(
            data_dir,
            "Wine inventory: database damaged, NO usable backup — app not started",
            f"{problem}\n\nDamaged files kept as: {', '.join(moved) or 'none'}\n"
            "No backup passed verification. Restore from Hyper Backup / snapshots, then "
            f"delete {MARKER} in the data folder.",
        )
        return StartupResult("failed", problem)

    entry, source = found
    _restore(source, db)
    log.warning("startup: restored %s (created %s)", entry["file"], entry["created_at"])
    queue_alert(
        data_dir,
        "Wine inventory: database restored from backup",
        f"{problem}\n\nRestored {entry['file']}, taken {entry['created_at']}. Changes made "
        f"after that time are lost.\nDamaged files kept as: {', '.join(moved) or 'none'}",
    )
    return StartupResult("restored", problem, restored_from=entry["file"])


@dataclass
class VerifyReport:
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    backups_checked: int = 0
    photos_checked: int = 0

    @property
    def ok(self) -> bool:
        return not self.problems

    def to_text(self) -> str:
        lines = [
            f"Integrity check: {'OK' if self.ok else 'PROBLEMS FOUND'} "
            f"({self.backups_checked} backups, {self.photos_checked} photos checked)"
        ]
        lines += [f"  PROBLEM: {p}" for p in self.problems]
        lines += [f"  warning: {w}" for w in self.warnings]
        return "\n".join(lines)


def _referenced_photos(db: Path) -> set[str]:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
    try:
        sql = (
            "SELECT label_photo_path FROM wines WHERE label_photo_path IS NOT NULL "
            "UNION SELECT photo_path FROM tasting_events WHERE photo_path IS NOT NULL"
        )
        # captures arrived in 0008; a database restored from an older backup may
        # not have the table until it's migrated.
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'captures'").fetchone():
            sql += " UNION SELECT photo_path FROM captures WHERE photo_path IS NOT NULL"
        rows = conn.execute(sql).fetchall()
    finally:
        conn.close()
    return {Path(r[0]).name for r in rows}


def run_verify(data_dir: Path) -> VerifyReport:
    from wine.services.photos import uploads_dir

    data_dir = Path(data_dir)
    log = file_logger(data_dir, "integrity")
    report = VerifyReport()
    try:
        manifest = load_manifest(data_dir)
    except (OSError, ValueError) as exc:
        report.problems.append(f"backup manifest unreadable: {exc}")
        manifest = {"backups": [], "photos": {}}

    folder = backups_dir(data_dir)
    entries = sorted(manifest.get("backups", []), key=lambda e: e["created_at"])
    if not entries:
        report.warnings.append("no backups recorded yet")
    for entry in entries:
        path = folder / entry["file"]
        report.backups_checked += 1
        if not path.exists():
            report.problems.append(f"backup {entry['file']} is missing")
        elif sha256_file(path) != entry["sha256"]:
            report.problems.append(f"backup {entry['file']} has changed on disk (bit rot?)")
    if entries:
        newest = folder / entries[-1]["file"]
        if newest.exists():
            check = integrity_check(newest)
            if check != "ok":
                report.problems.append(
                    f"newest backup {newest.name} fails integrity_check: {check}"
                )
    listed = {e["file"] for e in entries}
    for stray in sorted(p.name for p in folder.glob("wine-*.db") if p.name not in listed):
        report.warnings.append(f"backup {stray} is not in the manifest")

    photos_dir = uploads_dir(data_dir)
    for name, info in sorted(manifest.get("photos", {}).items()):
        report.photos_checked += 1
        path = photos_dir / name
        if not path.exists():
            report.problems.append(f"photo {name} is missing")
        elif sha256_file(path) != info["sha256"]:
            report.problems.append(f"photo {name} has changed on disk")

    db = db_path(data_dir)
    if db.exists():
        check = check_live_database(db)
        if check != "ok":
            report.problems.append(f"live database fails quick_check: {check}")
        else:
            for name in sorted(_referenced_photos(db)):
                if not (photos_dir / name).exists():
                    report.problems.append(
                        f"photo {name} is referenced by the database but missing"
                    )

    (log.info if report.ok else log.error)("verify: %s", report.to_text().replace("\n", " | "))
    return report


def main(argv: list[str]) -> int:
    command = argv[1] if len(argv) > 1 else ""
    data_dir = data_dir_from_env()
    if command == "startup":
        result = run_startup(data_dir)
        print(
            f"integrity startup: {result.status}" + (f" — {result.detail}" if result.detail else "")
        )
        return 0 if result.status in ("ok", "fresh", "restored") else 1
    if command == "verify":
        report = run_verify(data_dir)
        print(report.to_text())
        return 0 if report.ok else 1
    print("usage: python -m wine.integrity startup|verify", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
