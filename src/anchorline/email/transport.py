"""One entry point for sending and probing mail, whichever transport MAIL_TRANSPORT selects."""

from __future__ import annotations

from typing import Any


def send_email(settings, to: list[str], subject: str, text: str, *, idempotency_key: str | None = None,
               in_reply_to: str | None = None) -> str:
    if settings.mail_transport == "gmail":
        from anchorline.email import gmail_client

        return gmail_client.send_email(settings, to, subject, text, idempotency_key=idempotency_key,
                                       in_reply_to=in_reply_to)
    from anchorline.email import resend_client

    return resend_client.send_email(settings, to, subject, text, idempotency_key=idempotency_key)


def already_sent(settings, key: str) -> bool:
    """Did an earlier attempt with this idempotency key already go out?

    Gmail: look in the Sent folder for the message's fixed Message-ID. Resend: the API's own
    Idempotency-Key (24 h) makes a repeat send a no-op, so a resend is safe and we answer False.
    """
    if settings.mail_transport == "gmail":
        from anchorline.email import gmail_client

        return gmail_client.sent_contains(settings, key)
    return False


def find_by_subject(settings, subject: str, wait_seconds: float = 60) -> dict[str, Any] | None:
    if settings.mail_transport == "gmail":
        from anchorline.email import gmail_client

        return gmail_client.find_by_subject(settings, subject, wait_seconds=wait_seconds)
    from anchorline.email import resend_client

    return resend_client.find_received_by_subject(settings, subject, wait_seconds=wait_seconds)


def label(settings) -> str:
    return "Gmail SMTP/IMAP" if settings.mail_transport == "gmail" else "Resend"
