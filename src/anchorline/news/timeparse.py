"""Turn source timestamps into aware UTC datetimes. Anything ambiguous returns None."""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime


def parse_timestamp(value: str | None) -> datetime | None:
    """Parse ISO-8601 (EDGAR, Alpaca, Atom) or RFC-822 (RSS pubDate) into UTC.

    A timestamp without an explicit zone or offset is rejected (None): guessing the zone could
    make stale news look fresh. RFC-822 zone names such as GMT/EST/EDT are explicit and accepted.
    """
    if value is None:
        return None
    s = value.strip()
    if not s:
        return None
    # ISO-8601
    iso = s[:-1] + "+00:00" if s.endswith(("Z", "z")) else s
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        dt = None
    if dt is not None:
        return dt.astimezone(timezone.utc) if dt.tzinfo is not None else None
    # RFC-822 / RFC-2822
    try:
        dt = parsedate_to_datetime(s)
    except (TypeError, ValueError, IndexError):
        return None
    if dt is None or dt.tzinfo is None:
        # parsedate_to_datetime returns naive for "-0000" or unknown zone names.
        return None
    return dt.astimezone(timezone.utc)
