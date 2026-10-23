import os
from datetime import timedelta
from pathlib import Path
from typing import Any

from dotenv import load_dotenv


def env(name: str, default: str | None = None) -> str | None:
    """os.environ.get, minus one pair of matching surrounding quotes.

    `docker run --env-file` passes `KEY='value'` through with the quotes, while
    Compose and python-dotenv strip them; this makes all three agree (the
    password hash must be quoted in .env files because it contains `$`).
    """
    raw = os.environ.get(name)
    if raw is None:
        return default
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "'\"":
        raw = raw[1:-1]
    return raw


def env_bool(name: str, default: bool) -> bool:
    raw = env(name)
    if raw is None or raw.strip() == "":
        return default
    value = raw.strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise RuntimeError(f"{name} must be true or false, got {raw!r}")


def load_config() -> dict[str, Any]:
    """Build Flask config from environment variables (and .env in development)."""
    load_dotenv()
    return {
        "SECRET_KEY": env("SECRET_KEY") or None,
        "DATA_DIR": Path(env("DATA_DIR", "./data")).resolve(),
        "APP_PASSWORD_HASH": env("APP_PASSWORD_HASH") or None,
        "SMTP_HOST": env("SMTP_HOST") or None,
        "SMTP_PORT": int(env("SMTP_PORT", "587")),
        "SMTP_USERNAME": env("SMTP_USERNAME") or None,
        "SMTP_PASSWORD": env("SMTP_PASSWORD") or None,
        "SMTP_FROM": env("SMTP_FROM") or None,
        # Fallback recipient for alerts when the DB setting is empty or the DB
        # itself is unreadable (which is exactly when an alert matters most).
        "ALERT_EMAIL": env("ALERT_EMAIL") or None,
        "JSON_SORT_KEYS": False,
        # Largest request body accepted (photo uploads: 15 MB image + form overhead).
        "MAX_CONTENT_LENGTH": 16 * 1024 * 1024,
        # Session cookie. Secure is on by default (the app is served over HTTPS
        # via Tailscale); set SESSION_COOKIE_SECURE=false for plain-http local dev.
        "SESSION_COOKIE_NAME": "wine_session",
        "SESSION_COOKIE_SECURE": env_bool("SESSION_COOKIE_SECURE", True),
        "SESSION_COOKIE_HTTPONLY": True,
        "SESSION_COOKIE_SAMESITE": "Lax",
        "PERMANENT_SESSION_LIFETIME": timedelta(days=30),
        # Number of reverse proxies in front of the app whose X-Forwarded-For
        # to trust (1 behind Tailscale serve, 0 when hit directly).
        "PROXY_FIX_X_FOR": int(env("PROXY_FIX_X_FOR", "0")),
    }
