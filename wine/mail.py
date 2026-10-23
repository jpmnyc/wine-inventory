"""Outgoing email (alerts, digest, test message). One function, plain text.

SMTP settings come from the environment (DESIGN.md "Auth / settings"):
SMTP_HOST, SMTP_PORT (587 STARTTLS; 465 implicit TLS), SMTP_USERNAME,
SMTP_PASSWORD, SMTP_FROM.
"""

import smtplib
import ssl
from collections.abc import Mapping
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Any

TIMEOUT_S = 20


class MailNotConfigured(RuntimeError):
    pass


class MailError(RuntimeError):
    pass


def mail_configured(config: Mapping[str, Any]) -> bool:
    return bool(config.get("SMTP_HOST") and config.get("SMTP_FROM"))


def send_email(config: Mapping[str, Any], to: str, subject: str, body: str) -> None:
    if not mail_configured(config):
        raise MailNotConfigured("Set SMTP_HOST and SMTP_FROM to send email.")
    msg = EmailMessage()
    msg["From"] = config["SMTP_FROM"]
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=False)
    msg["Message-ID"] = make_msgid(domain="wine-inventory.local")
    msg.set_content(body)

    host, port = config["SMTP_HOST"], int(config.get("SMTP_PORT") or 587)
    context = ssl.create_default_context()
    try:
        if port == 465:
            server: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=TIMEOUT_S, context=context)
        else:
            server = smtplib.SMTP(host, port, timeout=TIMEOUT_S)
        with server:
            if port != 465:
                server.starttls(context=context)
            if config.get("SMTP_USERNAME"):
                server.login(config["SMTP_USERNAME"], config.get("SMTP_PASSWORD") or "")
            server.send_message(msg)
    except (smtplib.SMTPException, OSError) as exc:
        raise MailError(f"{type(exc).__name__}: {exc}") from None
