"""Small Resend REST client: send, list received, retrieve received.

We call the documented HTTPS endpoints with httpx instead of the `resend` SDK because the SDK keeps
the API key in a module global and (v2.57.0) does not type the `authentication` field we need in M6.

Endpoints (resend.com/docs, checked 2026-12-09):
- POST /emails                  send; optional Idempotency-Key header (24 h)
- GET  /emails/receiving        list received (metadata only, no body)
- GET  /emails/receiving/{id}   full message incl. text, headers and
                                authentication {spf, dkim, dmarc}

Receiving is polled, so no public webhook endpoint is needed. Sender authentication rules are M6.
"""

from __future__ import annotations

import time
from typing import Any

import httpx

from anchorline.config import MailSettings, WorkerSettings

MailLike = MailSettings | WorkerSettings
from anchorline.net import call_with_retry


class ResendError(RuntimeError):
    pass


def _client(settings: MailLike, http: httpx.Client | None) -> httpx.Client:
    if http is not None:
        return http
    return httpx.Client(
        base_url=settings.resend_api_base,
        timeout=settings.http_timeout_seconds,
        headers={"Authorization": f"Bearer {settings.resend_api_key.get_secret_value()}"},
    )


def _check(r: httpx.Response) -> dict[str, Any]:
    if r.status_code >= 400:
        # The body carries an error name/message, never our key.
        raise ResendError(f"HTTP {r.status_code}: {r.text[:200]}")
    return r.json()


def send_email(
    settings: MailLike,
    to: list[str],
    subject: str,
    text: str,
    *,
    idempotency_key: str | None = None,
    http: httpx.Client | None = None,
) -> str:
    """Send a plain-text email from the system address. Returns Resend's email id."""
    c = _client(settings, http)
    headers = {"Idempotency-Key": idempotency_key} if idempotency_key else {}
    payload = {"from": settings.mail_address, "to": to, "subject": subject, "text": text}
    out = call_with_retry(
        "resend.send",
        lambda: _check(c.post("/emails", json=payload, headers=headers)),
        attempts=settings.http_retry_attempts,
    )
    return str(out.get("id"))


def list_received(
    settings: MailLike, *, limit: int = 50, after: str | None = None, http: httpx.Client | None = None
) -> dict[str, Any]:
    c = _client(settings, http)
    params: dict[str, Any] = {"limit": limit}
    if after:
        params["after"] = after
    return call_with_retry(
        "resend.receiving.list",
        lambda: _check(c.get("/emails/receiving", params=params)),
        attempts=settings.http_retry_attempts,
    )


def get_received(settings: MailLike, email_id: str, *, http: httpx.Client | None = None) -> dict[str, Any]:
    c = _client(settings, http)
    return call_with_retry(
        "resend.receiving.get",
        lambda: _check(c.get(f"/emails/receiving/{email_id}")),
        attempts=settings.http_retry_attempts,
    )


def find_received_by_subject(
    settings: MailLike,
    token: str,
    *,
    wait_seconds: float = 60,
    poll: float = 5,
    http: httpx.Client | None = None,
    sleep=time.sleep,
) -> dict[str, Any] | None:
    """Poll received mail for a subject containing token; return the full message or None."""
    deadline = time.monotonic() + wait_seconds
    while True:
        listing = list_received(settings, limit=20, http=http)
        for item in listing.get("data", []):
            if token in (item.get("subject") or ""):
                return get_received(settings, item["id"], http=http)
        if time.monotonic() >= deadline:
            return None
        sleep(poll)
