"""Shared bits for the maintenance commands (backup, integrity, alerts).

These run outside Flask (DSM Task Scheduler -> `docker exec ... python -m ...`),
so they read DATA_DIR from the environment like the app does.
"""

import json
import logging
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from wine.config import load_config


def data_dir_from_env() -> Path:
    return Path(load_config()["DATA_DIR"])


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def iso_z(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds") + "Z"


def file_logger(data_dir: Path, name: str) -> logging.Logger:
    """Logger writing to DATA_DIR/logs/<name>.log (and stderr)."""
    logger = logging.getLogger(f"wine.maintenance.{name}")
    path = (Path(data_dir) / "logs" / f"{name}.log").resolve()
    if not any(getattr(h, "baseFilename", None) == str(path) for h in logger.handlers):
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(path, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    return logger


def write_json_atomic(path: Path, data: Any) -> None:
    """Temp file + fsync + rename, so a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


# --- pending alerts -------------------------------------------------------------------
# Problems found by backup/integrity jobs are queued in a file (not the DB — the
# DB may be what's broken) and emailed by the alerts job (task 7.2).


def _alerts_path(data_dir: Path) -> Path:
    return Path(data_dir) / "logs" / "pending-alerts.jsonl"


def queue_alert(data_dir: Path, subject: str, body: str) -> None:
    path = _alerts_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps({"at": iso_z(utcnow()), "subject": subject, "body": body})
    with path.open("a", encoding="utf-8") as f:
        f.write(line + "\n")
        f.flush()
        os.fsync(f.fileno())


def pending_alerts(data_dir: Path) -> list[dict[str, str]]:
    path = _alerts_path(data_dir)
    if not path.exists():
        return []
    alerts = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            alerts.append(json.loads(line))
        except json.JSONDecodeError:
            alerts.append({"at": "", "subject": "Unreadable alert entry", "body": line})
    return alerts


def clear_alerts(data_dir: Path) -> None:
    _alerts_path(data_dir).unlink(missing_ok=True)
