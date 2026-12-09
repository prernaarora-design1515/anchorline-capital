"""Build and send a report exactly once per day (and the final wrap-up once).

How "exactly once" holds, even across crashes and restarts:
1. The report is keyed `report:<US date>` (or `wrapup:<date>`). `reports.report_key` and
   `emails_out.dedup_key` are UNIQUE, so two workers cannot both create it.
2. The facts and the email text are frozen when the row is created. A retry re-sends the same text.
3. Before every send the attempt is committed (status `sending`, attempts+1). If the process dies
   after the mail server accepted the message but before we recorded `sent`, the next attempt first
   asks the transport whether that message already went out (Gmail: the Sent folder, looked up by the
   message's fixed Message-ID; Resend: its 24h Idempotency-Key does the same server-side).
4. A failed send raises, so the scheduler records the error and retries on its next slot: late, not never.

Recipients come only from REPORT_RECIPIENTS. Nothing in a report or an email can add one.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Callable

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from anchorline.db.models import Decision, EmailOut, Report, Trade
from anchorline.log import get_logger
from anchorline.report.facts import collect, window_start_for
from anchorline.report.render import render, subject
from anchorline.report.wording import word_summary
from anchorline.timeutil import ensure_utc

log = get_logger("anchorline.report")


class ReportNotSent(RuntimeError):
    """Raised after a failed send so the scheduler records it and retries later."""


@dataclass
class ReportResult:
    key: str
    status: str  # sent | already_sent | confirmed_sent
    attempts: int
    summary_source: str
    to_count: int


def report_key(kind: str, d: date) -> str:
    return f"{'wrapup' if kind == 'wrapup' else 'report'}:{d.isoformat()}"


def is_sent(sf: sessionmaker, key: str) -> bool:
    with sf() as s:
        return s.scalar(select(EmailOut.status).where(EmailOut.dedup_key == key)) == "sent"


def _fallback_start(s, now: datetime) -> datetime:
    """First report ever: cover everything the system has done (earliest decision or trade), else 24 h."""
    firsts = [s.scalar(select(Decision.created_at).order_by(Decision.created_at).limit(1)),
              s.scalar(select(Trade.created_at).order_by(Trade.created_at).limit(1))]
    firsts = [ensure_utc(x) for x in firsts if x is not None]
    return min(firsts) if firsts else now - timedelta(hours=24)


def build(sf: sessionmaker, settings, *, kind: str, report_date: date, now: datetime, broker=None, guard=None,
          llm=None, final_day: date | None = None) -> tuple[Report, EmailOut]:
    """Create (or load) the frozen report and its outgoing email row."""
    key = report_key(kind, report_date)
    recipients = list(getattr(settings, "report_recipients", []) or [])
    with sf() as s:
        rep = s.scalar(select(Report).where(Report.report_key == key))
        if rep is not None:
            return rep, s.get(EmailOut, rep.email_out_id)
        if not recipients:
            raise ReportNotSent("REPORT_RECIPIENTS is empty; nothing created, will retry")
        ws, prev = window_start_for(s, kind, _fallback_start(s, now))
        facts = collect(s, kind=kind, report_date=report_date, window_start=ws, window_end=now, broker=broker,
                        starting_equity=float(getattr(settings, "pilot_starting_equity", 100_000.0)),
                        previous_key=prev, final_day=final_day)
    summary, source, why = word_summary(facts, guard=guard, llm=llm)
    facts["summary_note"] = why
    body = render(facts, summary, source)
    with sf() as s:
        eo = EmailOut(dedup_key=key, kind="report" if kind == "daily" else "wrapup", to_addrs={"to": recipients},
                      subject=subject(facts), body=body, status="pending", attempts=0)
        s.add(eo)
        s.flush()
        rep = Report(report_key=key, kind=kind, report_date=report_date, window_start=ensure_utc(datetime.fromisoformat(facts["window_start"])), window_end=ensure_utc(now), facts=facts,
                     summary=summary, summary_source=source, email_out_id=eo.id, created_at=ensure_utc(now))
        s.add(rep)
        try:
            s.commit()
        except IntegrityError:  # another worker created it first: use theirs
            s.rollback()
            rep = s.scalar(select(Report).where(Report.report_key == key))
            return rep, s.get(EmailOut, rep.email_out_id)
        log.info("report_built", key=key, summary_source=source, bought=len(facts["bought"]),
                 sold=len(facts["sold"]), problems=len(facts["problems"]))
        return rep, eo


def send_report(sf: sessionmaker, settings, *, kind: str, report_date: date, now: datetime, broker=None,
                guard=None, llm=None, final_day: date | None = None,
                send: Callable | None = None, already_sent: Callable | None = None) -> ReportResult:
    rep, eo = build(sf, settings, kind=kind, report_date=report_date, now=now, broker=broker, guard=guard, llm=llm,
                    final_day=final_day)
    key = rep.report_key
    if send is None or already_sent is None:
        from anchorline.email import transport

        send = send or transport.send_email
        already_sent = already_sent or transport.already_sent
    with sf() as s:
        eo = s.get(EmailOut, eo.id)
        to = list((eo.to_addrs or {}).get("to") or [])
        if eo.status == "sent":
            return ReportResult(key, "already_sent", eo.attempts, rep.summary_source, len(to))
        if eo.attempts > 0:  # an earlier attempt may have gone out before we could record it
            try:
                if already_sent(settings, key):
                    eo.status, eo.sent_at, eo.last_error = "sent", ensure_utc(now), None
                    s.commit()
                    log.info("report_confirmed_sent", key=key)
                    return ReportResult(key, "confirmed_sent", eo.attempts, rep.summary_source, len(to))
            except Exception as e:  # noqa: BLE001 - cannot tell: do not risk a duplicate, retry later
                eo.last_error = f"sent-check failed: {type(e).__name__}: {str(e)[:300]}"
                s.commit()
                raise ReportNotSent(f"{key}: could not confirm an earlier attempt ({eo.last_error}); will retry") from e
        eo.attempts += 1
        eo.status = "sending"
        s.commit()
        try:
            send(settings, to, eo.subject, eo.body, idempotency_key=key)
        except Exception as e:  # noqa: BLE001
            eo.status, eo.last_error = "failed", f"{type(e).__name__}: {str(e)[:500]}"
            s.commit()
            log.error("report_send_failed", key=key, attempts=eo.attempts, error=eo.last_error)
            raise ReportNotSent(f"{key}: send failed (attempt {eo.attempts}): {eo.last_error}") from e
        eo.status, eo.sent_at, eo.last_error = "sent", ensure_utc(now), None
        s.commit()
        log.info("report_sent", key=key, attempts=eo.attempts, to_count=len(to))
        return ReportResult(key, "sent", eo.attempts, rep.summary_source, len(to))
