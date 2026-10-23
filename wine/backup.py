"""Hourly database backups: `python -m wine.backup` (DESIGN.md "Backup & Integrity").

1. Take a consistent copy with SQLite's online backup API (safe while the app runs).
2. `PRAGMA integrity_check` the copy; a bad copy is deleted and an alert queued.
3. Skip if the data is identical to the last backup (content fingerprint).
4. Record SHA-256 + fingerprint in backups/manifest.json; hash new/changed photos.
5. Prune: keep the newest 48, the newest per day for 30 days, per month for 12.
"""

import hashlib
import json
import os
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from wine.db import db_path
from wine.maintenance import (
    data_dir_from_env,
    file_logger,
    iso_z,
    queue_alert,
    utcnow,
    write_json_atomic,
)

KEEP_RECENT = 48
KEEP_DAILY = 30
KEEP_MONTHLY = 12
BUSY_TIMEOUT_S = 30
MANIFEST_VERSION = 1


def backups_dir(data_dir: Path) -> Path:
    return Path(data_dir) / "backups"


def manifest_path(data_dir: Path) -> Path:
    return backups_dir(data_dir) / "manifest.json"


def load_manifest(data_dir: Path) -> dict[str, Any]:
    path = manifest_path(data_dir)
    if not path.exists():
        return {"version": MANIFEST_VERSION, "backups": [], "photos": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def save_manifest(data_dir: Path, manifest: dict[str, Any]) -> None:
    write_json_atomic(manifest_path(data_dir), manifest)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def integrity_check(path: Path, *, quick: bool = False) -> str:
    """'ok', or SQLite's description of the damage (incl. 'not a database')."""
    pragma = "quick_check" if quick else "integrity_check"
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=BUSY_TIMEOUT_S)
        try:
            rows = conn.execute(f"PRAGMA {pragma}").fetchall()
        finally:
            conn.close()
    except sqlite3.DatabaseError as exc:
        return str(exc)
    result = "; ".join(str(r[0]) for r in rows)
    return "ok" if result == "ok" else result


def content_fingerprint(path: Path) -> str:
    """Hash of the schema and every row, in a fixed order.

    Two backups of unchanged data can differ byte-for-byte (SQLite header
    counters), so "did anything change?" is answered from the content.
    """
    h = hashlib.sha256()
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        tables = conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        for name, sql in tables:
            h.update(f"{name}\0{sql}\0".encode())
            for row in conn.execute(f'SELECT * FROM "{name}" ORDER BY rowid'):
                h.update(repr(row).encode())
                h.update(b"\n")
    finally:
        conn.close()
    return h.hexdigest()


def copy_database(source: Path, dest: Path) -> None:
    """Consistent snapshot of a live database (WAL included) via the backup API."""
    src = sqlite3.connect(source, timeout=BUSY_TIMEOUT_S)
    try:
        dst = sqlite3.connect(dest)
        try:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")  # self-contained single file
        finally:
            dst.close()
    finally:
        src.close()
    with dest.open("rb+") as f:
        os.fsync(f.fileno())


@dataclass
class BackupResult:
    status: str  # "created", "skipped", "failed", "no_database"
    file: str | None = None
    detail: str = ""
    pruned: tuple[str, ...] = ()


def _backup_name(now: datetime) -> str:
    return f"wine-{now:%Y%m%d-%H%M%S}.db"


def _parse_created(entry: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(entry["created_at"].removesuffix("Z"))


def choose_kept(entries: list[dict[str, Any]]) -> set[str]:
    """Grandfather-father-son retention over manifest entries (any order)."""
    newest_first = sorted(entries, key=_parse_created, reverse=True)
    keep = {e["file"] for e in newest_first[:KEEP_RECENT]}
    days: dict[Any, str] = {}
    months: dict[Any, str] = {}
    for e in newest_first:
        created = _parse_created(e)
        if len(days) < KEEP_DAILY:
            days.setdefault(created.date(), e["file"])
        if len(months) < KEEP_MONTHLY:
            months.setdefault((created.year, created.month), e["file"])
    return keep | set(days.values()) | set(months.values())


def _hash_photos(data_dir: Path, manifest: dict[str, Any]) -> int:
    """Hash new/changed photos (by size/mtime), forget deleted ones.

    Returns how many manifest entries changed (added, updated or removed).
    """
    from wine.services.photos import is_photo_filename, uploads_dir

    known: dict[str, Any] = manifest.setdefault("photos", {})
    folder = uploads_dir(data_dir)
    present = set()
    hashed = 0
    if folder.exists():
        for path in folder.iterdir():
            if not is_photo_filename(path.name):
                continue
            present.add(path.name)
            stat = path.stat()
            entry = known.get(path.name)
            if entry and entry["size"] == stat.st_size and entry["mtime"] == stat.st_mtime:
                continue
            known[path.name] = {
                "sha256": sha256_file(path),
                "size": stat.st_size,
                "mtime": stat.st_mtime,
            }
            hashed += 1
    for gone in set(known) - present:  # photo deleted in the app
        del known[gone]
        hashed += 1
    return hashed


def run_backup(data_dir: Path, now: datetime | None = None) -> BackupResult:
    data_dir = Path(data_dir)
    log = file_logger(data_dir, "backup")
    now = now or utcnow()
    source = db_path(data_dir)
    if not source.exists():
        log.info("No database yet; nothing to back up.")
        return BackupResult("no_database")

    folder = backups_dir(data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    manifest = load_manifest(data_dir)
    name = _backup_name(now)
    tmp = folder / f".{name}.part"
    tmp.unlink(missing_ok=True)

    try:
        copy_database(source, tmp)
        check = integrity_check(tmp)
        if check != "ok":
            tmp.unlink(missing_ok=True)
            log.error("Backup copy failed integrity_check: %s", check)
            queue_alert(
                data_dir,
                "Wine inventory: backup failed integrity check",
                f"The {iso_z(now)} backup copy was damaged and was discarded.\n\n{check}\n\n"
                "The live database may be damaged; it is re-checked on the next app start.",
            )
            return BackupResult("failed", detail=check)

        fingerprint = content_fingerprint(tmp)
        last = manifest["backups"][-1] if manifest["backups"] else None
        photos_changed = _hash_photos(data_dir, manifest)
        if last and last.get("content_hash") == fingerprint:
            tmp.unlink(missing_ok=True)
            if photos_changed:
                save_manifest(data_dir, manifest)
            log.info("Unchanged since %s; skipped.", last["file"])
            return BackupResult("skipped", file=last["file"])

        final = folder / name
        os.replace(tmp, final)
        manifest["backups"].append(
            {
                "file": name,
                "sha256": sha256_file(final),
                "content_hash": fingerprint,
                "size": final.stat().st_size,
                "created_at": iso_z(now),
                "integrity": "ok",
            }
        )
        keep = choose_kept(manifest["backups"])
        pruned = tuple(e["file"] for e in manifest["backups"] if e["file"] not in keep)
        manifest["backups"] = [e for e in manifest["backups"] if e["file"] in keep]
        save_manifest(data_dir, manifest)  # manifest first, then delete files
        for old in pruned:
            (folder / old).unlink(missing_ok=True)
        log.info("Created %s (%d photo changes, %d pruned).", name, photos_changed, len(pruned))
        return BackupResult("created", file=name, pruned=pruned)
    except Exception as exc:
        tmp.unlink(missing_ok=True)
        log.exception("Backup failed")
        queue_alert(data_dir, "Wine inventory: backup failed", f"{type(exc).__name__}: {exc}")
        return BackupResult("failed", detail=str(exc))


def main() -> int:
    result = run_backup(data_dir_from_env())
    print(f"backup: {result.status}" + (f" {result.file}" if result.file else ""))
    return 1 if result.status == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
