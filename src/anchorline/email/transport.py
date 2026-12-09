"""SMTP send and IMAP read for the dedicated system mailbox.

M0 only needs a round-trip probe. Reading instructions and authentication come in M6.
"""

from __future__ import annotations

import imaplib
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from anchorline.config import WorkerSettings


def send_message(
    settings: WorkerSettings, to: list[str], subject: str, body: str, *, headers: dict[str, str] | None = None
) -> str:
    """Send a plain-text message. Returns the Message-ID."""
    msg = EmailMessage()
    msg["From"] = settings.mail_address
    msg["To"] = ", ".join(to)
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=False)
    msg_id = make_msgid(domain=settings.mail_address.split("@")[-1])
    msg["Message-ID"] = msg_id
    for k, v in (headers or {}).items():
        msg[k] = v
    msg.set_content(body)

    ctx = ssl.create_default_context()
    timeout = settings.http_timeout_seconds
    if settings.smtp_port == 465:
        with smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=timeout, context=ctx) as s:
            s.login(settings.mail_address, settings.mail_app_password.get_secret_value())
            s.send_message(msg)
    else:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=timeout) as s:
            s.starttls(context=ctx)
            s.login(settings.mail_address, settings.mail_app_password.get_secret_value())
            s.send_message(msg)
    return msg_id


def imap_connect(settings: WorkerSettings) -> imaplib.IMAP4_SSL:
    conn = imaplib.IMAP4_SSL(
        settings.imap_host,
        settings.imap_port,
        ssl_context=ssl.create_default_context(),
        timeout=settings.http_timeout_seconds,
    )
    conn.login(settings.mail_address, settings.mail_app_password.get_secret_value())
    return conn


def find_by_subject(settings: WorkerSettings, token: str, *, wait_seconds: float = 60, poll: float = 5) -> str | None:
    """Poll the mailbox (read-only) for a message whose subject contains token.

    Searches INBOX and, on Gmail, All Mail (a message sent to oneself may skip INBOX).
    Returns the folder it was found in, or None.
    """
    folders = ["INBOX"]
    if "gmail" in settings.imap_host:
        folders.append('"[Gmail]/All Mail"')
    deadline = time.monotonic() + wait_seconds
    while True:
        conn = imap_connect(settings)
        try:
            for folder in folders:
                typ, _ = conn.select(folder, readonly=True)
                if typ != "OK":
                    continue
                typ, data = conn.search(None, "SUBJECT", f'"{token}"')
                if typ == "OK" and data and data[0].split():
                    return folder.strip('"')
        finally:
            try:
                conn.logout()
            except Exception:  # noqa: BLE001
                pass
        if time.monotonic() >= deadline:
            return None
        time.sleep(poll)
