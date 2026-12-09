"""Store UTC; show IST and US Eastern."""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
ET = ZoneInfo("America/New_York")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        # Naive values only come from SQLite in tests; we always write UTC.
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def fmt_triple(dt: datetime | None) -> dict[str, str | None]:
    if dt is None:
        return {"utc": None, "ist": None, "et": None}
    u = ensure_utc(dt)
    return {
        "utc": u.strftime("%Y-%m-%d %H:%M:%S UTC"),
        "ist": u.astimezone(IST).strftime("%Y-%m-%d %H:%M:%S IST"),
        "et": u.astimezone(ET).strftime("%Y-%m-%d %H:%M:%S %Z"),
    }
