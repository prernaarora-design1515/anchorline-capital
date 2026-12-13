"""How regularly the worker ticked while the US market was open (for the staleness alert in the report).

Pure functions over tick times and Alpaca sessions, so they are easy to test and to replay.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from statistics import median

STALE_IN_MARKET = timedelta(minutes=15)


def market_gaps(ticks: list[datetime], sessions: list[tuple[datetime, datetime]], start: datetime, end: datetime,
                threshold: timedelta = STALE_IN_MARKET) -> list[dict]:
    """Stretches longer than `threshold` with no tick while the market was open, inside [start, end)."""
    ticks = sorted(ticks)
    out: list[dict] = []
    for o, c in sessions:
        a, b = max(o, start), min(c, end)
        if a >= b:
            continue
        before = [t for t in ticks if t <= a]
        cursor = before[-1] if before else None
        for t in [t for t in ticks if a < t <= b] + [b]:
            frm = max(cursor, a) if cursor else a
            if t - frm > threshold:
                out.append({"from": frm.isoformat(), "to": t.isoformat(), "minutes": int((t - frm).total_seconds() // 60),
                            "ongoing": t == b and b == end})
            cursor = t if t != b else cursor
    return out


def gap_stats(times: list[datetime]) -> dict:
    """Median and worst gap (minutes) between consecutive times, e.g. scheduled GitHub runs."""
    t = sorted(times)
    gaps = [(b - a).total_seconds() / 60 for a, b in zip(t, t[1:])]
    if not gaps:
        return {"runs": len(t), "median_min": None, "worst_min": None, "over_10_min": 0}
    return {"runs": len(t), "median_min": round(median(gaps), 1), "worst_min": round(max(gaps), 1),
            "over_10_min": sum(g > 10 for g in gaps)}
