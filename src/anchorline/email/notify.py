"""Operator alert emails (watchdog restarts, unhealthy worker). At most one per dedup key.

Recipients come only from REPORT_RECIPIENTS (env). Nothing here can add a recipient. If mail is not
configured or sending fails, the attempt is stored in `emails_out` and logged; it never raises.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from anchorline.db.models import EmailOut
from anchorline.log import get_logger
from anchorline.timeutil import utcnow

log = get_logger("anchorline.notify")


def notify_operator(sf: sessionmaker, settings, *, key: str, subject: str, body: str, send=None) -> str:
    recipients = list(getattr(settings, "report_recipients", []) or [])
    with sf() as s:
        row = s.scalar(select(EmailOut).where(EmailOut.dedup_key == key))
        if row is not None and row.status == "sent":
            return "already_sent"
        if row is None:
            row = EmailOut(dedup_key=key[:128], kind="alert", to_addrs={"to": recipients},
                           subject=f"[Anchorline] {subject}"[:500], body=body, status="pending")
            s.add(row)
            s.commit()
        if not recipients:
            row.status, row.last_error = "failed", "REPORT_RECIPIENTS is empty"
            s.commit()
            log.error("operator_alert_not_sent", key=key, reason="no recipients", subject=subject)
            return "no_recipients"
        try:
            if send is None:
                from anchorline.email.transport import send_email as send
            send(settings, recipients, row.subject, body, idempotency_key=key)
            row.status, row.sent_at = "sent", utcnow()
        except Exception as e:  # noqa: BLE001 - alerting must never crash the caller
            row.status, row.last_error = "failed", f"{type(e).__name__}: {str(e)[:500]}"
            log.error("operator_alert_failed", key=key, error=row.last_error)
        row.attempts += 1
        s.commit()
        return row.status
