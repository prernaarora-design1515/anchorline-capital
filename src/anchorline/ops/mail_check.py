"""Mail end-to-end check: send to the system address, read it back, show the auth verdicts."""

from __future__ import annotations

import uuid

from anchorline.config import MailSettings
from anchorline.email import transport


def probe_round_trip(settings: MailSettings, wait_seconds: float = 90) -> dict:
    token = f"anchorline-mail-check-{uuid.uuid4().hex[:12]}"
    sent_id = transport.send_email(settings, [settings.mail_address], token,
                                   "Automated mail round-trip check from Anchorline. No action needed.",
                                   idempotency_key=token)
    msg = transport.find_by_subject(settings, token, wait_seconds=wait_seconds)
    return {"token": token, "sent_id": sent_id, "received": msg is not None,
            "received_id": (msg or {}).get("id"), "from": (msg or {}).get("from"),
            "authentication": (msg or {}).get("authentication"),
            "transport": transport.label(settings),
            "header_names": (msg or {}).get("header_names") or sorted((msg or {}).get("headers", {}) or {})}


def recent_received(settings: MailSettings, n: int = 10) -> list[dict]:
    if settings.mail_transport == "gmail":
        from anchorline.email.gmail_client import fetch_recent

        recs, _, _ = fetch_recent(settings, known=lambda _k: False)
        return [{"id": r.get("message_id"), "created_at": r.get("received_at"), "from": r.get("from"),
                 "subject": r.get("subject")} for r in recs[-n:]]
    from anchorline.email.resend_client import list_received

    return [{"id": d.get("id"), "created_at": d.get("created_at"), "from": d.get("from"), "subject": d.get("subject")}
            for d in (list_received(settings, limit=n).get("data") or [])]
