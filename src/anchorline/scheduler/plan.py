"""The daily cycle, derived only from Alpaca's calendar (no hard-coded market days).

Phases (US Eastern):
  premarket     08:00 -> open          ingest overnight/weekend news, build candidates (no LLM entries)
  opening_wait  open -> open+15 min    exits and protection only; let the opening auction settle
  session       open+15 -> close-30    ingest, decide and trade on a loop; monitor stops/targets/caps
  closing       close-30 -> close      no entries; time exits run with a safety margin
  after_close   close -> close+90 min  reconcile, close snapshot, outcomes
  overnight     everything else on a trading day, and whole non-trading days
"""

from __future__ import annotations

from datetime import datetime, time, timedelta

from anchorline.execution.broker import ET, SessionDay

PREMARKET_START = time(8, 0)
OPEN_WAIT = timedelta(minutes=15)
CLOSE_MARGIN = timedelta(minutes=30)
AFTER_CLOSE = timedelta(minutes=90)

# Minutes between runs of each job in each phase. Missing = the job does not run in that phase.
CADENCE: dict[str, dict[str, int]] = {
    "ingest": {"premarket": 10, "opening_wait": 5, "session": 5, "closing": 10, "after_close": 30, "overnight": 60},
    "signals": {"premarket": 30, "session": 5},
    "execute": {"opening_wait": 1, "session": 1, "closing": 1, "after_close": 30},
    "inbox": {"premarket": 5, "opening_wait": 5, "session": 5, "closing": 5, "after_close": 5, "overnight": 15},
}
ORDER = ["ingest", "inbox", "execute", "signals"]  # exits before new decisions; decisions feed the next execute


def phase(now: datetime, today: SessionDay | None) -> str:
    if today is None:
        return "overnight"
    if now < today.open:
        return "premarket" if now.astimezone(ET).time() >= PREMARKET_START else "overnight"
    if now < today.open + OPEN_WAIT:
        return "opening_wait"
    if now < today.close - CLOSE_MARGIN:
        return "session"
    if now < today.close:
        return "closing"
    if now < today.close + AFTER_CLOSE:
        return "after_close"
    return "overnight"


def bucket_key(now: datetime, minutes: int) -> str:
    """Run key for a cadence bucket: the same bucket never runs twice (job_runs unique key)."""
    t = now.astimezone(ET)
    m = (t.hour * 60 + t.minute) // minutes * minutes
    return f"{t:%Y-%m-%d}T{m // 60:02d}:{m % 60:02d}ET/{minutes}m"
