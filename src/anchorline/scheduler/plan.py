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
    # Account snapshot for the dashboard: every 5 min while the market is open, hourly otherwise.
    "snapshot": {"premarket": 60, "opening_wait": 5, "session": 5, "closing": 5, "after_close": 30, "overnight": 60},
    "inbox": {"premarket": 5, "opening_wait": 5, "session": 5, "closing": 5, "after_close": 5, "overnight": 15},
}
ORDER = ["ingest", "inbox", "execute", "snapshot", "signals"]  # exits before new decisions; decisions feed the next execute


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


# ---------------------------------------------------------------------- M5 reports
WRAPUP_DELAY = timedelta(minutes=20)  # after the final close: flatten and reconcile have run
WRAPUP_WINDOW = timedelta(days=3)
REPORT_RETRY_MINUTES = 15  # a failed send is retried in the next 15-minute slot


def due_reports(now: datetime, cal: list[SessionDay], *, final_day, report_time: time) -> list[tuple[str, object]]:
    """Which reports should exist by now: (kind, US date).

    daily:  each trading day from `report_time` ET (08:30 ET = 19:00 IST in December, before the open)
            until the end of that US day, so missed ticks catch it up (late rather than never).
    wrapup: once, from 20 minutes after the final day's close, for up to 3 days.
    """
    from anchorline.execution.broker import session_for

    et = now.astimezone(ET)
    out: list[tuple[str, object]] = []
    today = session_for(cal, et.date())
    if today is not None and et.time() >= report_time:
        out.append(("daily", today.date))
    final = session_for(cal, final_day)
    if final is not None and final.close + WRAPUP_DELAY <= now <= final.close + WRAPUP_WINDOW:
        out.append(("wrapup", final.date))
    return out
