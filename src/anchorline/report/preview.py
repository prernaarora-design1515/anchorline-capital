"""Report previews and test sends. Nothing here writes to the database or uses the daily report key.

- `demo`: an in-memory database with the M3 demo (one complete trade on the fake broker) -> a report
  with trades. No network, no credentials.
- `live`: the configured database (read-only use: the session is rolled back) and, if Alpaca keys are
  set, the paper account -> today's real report as it would look now. With no trades it is the
  quiet-day version.
A test send goes to REPORT_RECIPIENTS with "[TEST]" in the subject and refuses the squad address
unless explicitly allowed (M5: test address first).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select

from anchorline.db.models import Decision
from anchorline.report.facts import collect, et_date
from anchorline.report.render import render, subject
from anchorline.report.wording import word_summary
from anchorline.timeutil import ensure_utc, utcnow

SQUAD = "squad_1@pg27.mesaschool.co"


@dataclass
class Preview:
    subject: str
    body: str
    facts: dict
    summary_source: str
    note: str | None


def _make(sf, *, broker, now: datetime, window_start: datetime, kind: str, starting_equity: float,
          guard=None, llm=None) -> Preview:
    with sf() as s:
        facts = collect(s, kind=kind, report_date=et_date(now), window_start=window_start, window_end=now,
                        broker=broker, starting_equity=starting_equity)
        s.rollback()  # preview only: nothing (not even a seeded policy row) is written
    summary, source, why = word_summary(facts, guard=guard, llm=llm)
    return Preview(subject(facts), render(facts, summary, source), facts, source, why)


def demo_preview(kind: str = "daily") -> Preview:
    from anchorline.execution.demo import run_exec_demo

    logging.disable(logging.CRITICAL)
    try:
        keep: dict = {}
        run_exec_demo(keep)
    finally:
        logging.disable(logging.NOTSET)
    sf, broker, now = keep["sf"], keep["broker"], ensure_utc(keep["clock"]["t"]) + timedelta(minutes=1)
    with sf() as s:
        first = s.scalar(select(Decision.created_at).order_by(Decision.created_at).limit(1))
    return _make(sf, broker=broker, now=now, window_start=ensure_utc(first) - timedelta(minutes=1), kind=kind,
                 starting_equity=100_000.0)


def live_preview(sf, settings, *, hours: float = 24, broker=None, guard=None, llm=None, kind: str = "daily") -> Preview:
    now = utcnow()
    return _make(sf, broker=broker, now=now, window_start=now - timedelta(hours=hours), kind=kind,
                 starting_equity=float(getattr(settings, "pilot_starting_equity", 100_000.0)), guard=guard, llm=llm)


def send_test(settings, p: Preview, *, allow_squad: bool = False, send=None) -> list[str]:
    to = list(getattr(settings, "report_recipients", []) or [])
    if not to:
        raise ValueError("REPORT_RECIPIENTS is empty")
    if any(a.strip().lower() == SQUAD for a in to) and not allow_squad:
        raise ValueError("REPORT_RECIPIENTS includes the squad address; M5 test sends go to a test address only")
    if send is None:
        from anchorline.email.transport import send_email as send
    key = f"report-test:{utcnow():%Y%m%dT%H%M%S}"
    send(settings, to, f"[TEST] {p.subject}", p.body, idempotency_key=key)
    return to
