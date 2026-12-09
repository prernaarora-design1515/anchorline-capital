"""Common shapes for ingested items, before they are stored."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class RawItem:
    """One item as a source produced it, mapped onto our common fields.

    `published_at` is None when the source gave no parseable time; such items are stored as
    rejected (`no_timestamp`) and never reach the decision engine.
    """

    source_key: str
    external_id: str
    url: str
    headline: str
    published_raw: str | None
    published_at: datetime | None
    summary: str | None = None
    body: str | None = None
    tickers: list[str] = field(default_factory=list)
    ciks: list[str] = field(default_factory=list)
    event_type: str | None = None
    scope: str = "company"  # company | macro
    meta: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class FetchResult:
    items: list[RawItem] = field(default_factory=list)
    malformed: int = 0  # entries skipped because they could not be parsed
    deferred: int = 0  # entries left for the next run (per-run detail-request cap reached)
