"""Resend end-to-end check: send to the system address, read it back, show the auth verdicts."""

from __future__ import annotations

import uuid

from anchorline.config import MailSettings
from anchorline.email.resend_client import find_received_by_subject, list_received, send_email


def probe_round_trip(settings: MailSettings, wait_seconds: float = 90) -> dict:
    token = f"anchorline-mail-check-{uuid.uuid4().hex[:12]}"
    sent_id = send_email(settings, [settings.mail_address], token,
                         "Automated Resend round-trip check from Anchorline. No action needed.",
                         idempotency_key=token)
    msg = find_received_by_subject(settings, token, wait_seconds=wait_seconds)
    return {"token": token, "sent_id": sent_id, "received": msg is not None,
            "received_id": (msg or {}).get("id"), "from": (msg or {}).get("from"),
            "authentication": (msg or {}).get("authentication"),
            "header_names": sorted((msg or {}).get("headers", {}) or {})}


def recent_received(settings: MailSettings, n: int = 10) -> list[dict]:
    return [{"id": d.get("id"), "created_at": d.get("created_at"), "from": d.get("from"), "subject": d.get("subject")}
            for d in (list_received(settings, limit=n).get("data") or [])]
