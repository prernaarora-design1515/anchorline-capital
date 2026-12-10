"""Deliver one `emails_out` row exactly once (same method as the daily report, see report/send.py).

The row is created (with frozen subject, body and recipients) in the same transaction as the change it
reports. Delivery: commit the attempt first; if an earlier attempt may have gone out, ask the transport
(Gmail: Sent folder by fixed Message-ID) before sending again. A failed send stays `failed` and is
retried by the next cycle; a failed sent-check never resends (no duplicates).
"""

from __future__ import annotations

from datetime import datetime
from typing import Callable

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from anchorline.db.models import EmailOut
from anchorline.log import get_logger
from anchorline.timeutil import ensure_utc

log = get_logger("anchorline.outbox")
MAX_ATTEMPTS = 8


def deliver(sf: sessionmaker, settings, eo_id: int, *, now: datetime, send: Callable | None = None,
            already_sent: Callable | None = None) -> str:
    if send is None or already_sent is None:
        from anchorline.email import transport

        send = send or transport.send_email
        already_sent = already_sent or transport.already_sent
    with sf() as s:
        eo = s.get(EmailOut, eo_id)
        if eo is None:
            return "missing"
        if eo.status == "sent":
            return "already_sent"
        if eo.attempts >= MAX_ATTEMPTS:
            return "gave_up"
        if eo.attempts > 0:
            try:
                if already_sent(settings, eo.dedup_key):
                    eo.status, eo.sent_at, eo.last_error = "sent", ensure_utc(now), None
                    s.commit()
                    return "confirmed_sent"
            except Exception as e:  # noqa: BLE001 - cannot tell: do not risk a duplicate
                eo.last_error = f"sent-check failed: {type(e).__name__}: {str(e)[:300]}"
                s.commit()
                return "unconfirmed"
        eo.attempts += 1
        eo.status = "sending"
        s.commit()
        to = list((eo.to_addrs or {}).get("to") or [])
        try:
            kw = {"idempotency_key": eo.dedup_key}
            if eo.in_reply_to:
                kw["in_reply_to"] = eo.in_reply_to
            send(settings, to, eo.subject, eo.body, **kw)
        except Exception as e:  # noqa: BLE001
            eo.status, eo.last_error = "failed", f"{type(e).__name__}: {str(e)[:500]}"
            s.commit()
            log.error("outbox_send_failed", key=eo.dedup_key, attempts=eo.attempts, error=eo.last_error)
            return "failed"
        eo.status, eo.sent_at, eo.last_error = "sent", ensure_utc(now), None
        s.commit()
        log.info("outbox_sent", key=eo.dedup_key, kind=eo.kind, to_count=len(to))
        return "sent"


def pending_ids(sf: sessionmaker, kinds: tuple[str, ...]) -> list[int]:
    with sf() as s:
        return list(s.scalars(select(EmailOut.id).where(EmailOut.kind.in_(kinds),
                                                        EmailOut.status.in_(("pending", "sending", "failed")),
                                                        EmailOut.attempts < MAX_ATTEMPTS).order_by(EmailOut.id)))
