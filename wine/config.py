import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv


def load_config() -> dict[str, Any]:
    """Build Flask config from environment variables (and .env in development)."""
    load_dotenv()
    return {
        "SECRET_KEY": os.environ.get("SECRET_KEY") or None,
        "DATA_DIR": Path(os.environ.get("DATA_DIR", "./data")).resolve(),
        "APP_PASSWORD_HASH": os.environ.get("APP_PASSWORD_HASH") or None,
        "SMTP_HOST": os.environ.get("SMTP_HOST") or None,
        "SMTP_PORT": int(os.environ.get("SMTP_PORT", "587")),
        "SMTP_USERNAME": os.environ.get("SMTP_USERNAME") or None,
        "SMTP_PASSWORD": os.environ.get("SMTP_PASSWORD") or None,
        "SMTP_FROM": os.environ.get("SMTP_FROM") or None,
        "JSON_SORT_KEYS": False,
    }
