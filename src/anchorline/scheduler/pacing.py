"""Pacing towards 20+ completed trades by the final day, WITHOUT lowering the quality bar.

Pacing never changes the score threshold (policy `min_score`, hard floor 0.4 in code, default 0.55)
and never forces a trade. It only reports whether the run is on track and how many entries per
remaining entry day would be needed, and it can cap entries so the pilot does not front-load
risk. On the final day, entries are allowed only before the entry cutoff, and the final-day
flatten closes them that same day.
"""

from __future__ import annotations

import math
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from anchorline.db.models import Trade
from anchorline.execution.broker import SessionDay

TARGET_COMPLETED = 20


def entry_days_left(sessions: list[SessionDay], today: date, final_day: date, *, today_open: bool) -> float:
    days = [s.date for s in sessions if today <= s.date <= final_day]
    if days and days[0] == today and not today_open:
        days = days[1:]
    # The final day counts half: entries only until the noon cutoff, and they must close the same day.
    return sum(0.5 if d == final_day else 1.0 for d in days)


def pace(s: Session, sessions: list[SessionDay], today: date, final_day: date, *, max_per_day: int,
         today_open: bool = True, target: int = TARGET_COMPLETED) -> dict:
    live = Trade.dry_run.is_(False)
    completed = s.scalar(select(func.count()).select_from(Trade).where(live, Trade.status == "closed")) or 0
    open_ = s.scalar(select(func.count()).select_from(Trade).where(
        live, Trade.status.in_(("pending_entry", "open", "exiting", "trimming")))) or 0
    needed = max(0, target - completed - open_)
    left = entry_days_left(sessions, today, final_day, today_open=today_open)
    per_day = math.inf if (needed and not left) else (needed / left if left else 0.0)
    status = "met" if needed == 0 else ("on_track" if per_day <= max_per_day else "behind")
    return {"target": target, "completed": completed, "open": open_, "needed_more_entries": needed,
            "entry_days_left": left, "entries_per_day_needed": None if math.isinf(per_day) else round(per_day, 2),
            "max_new_buys_per_day": max_per_day, "status": status,
            "note": "pacing never lowers the score threshold or forces a trade"}
