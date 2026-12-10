"""Stage 0: deterministic candidate rules (docs/M2_PLAN.md §2). No LLM, no network."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from anchorline.db.models import NewsItem, NewsItemTicker, Source
from anchorline.timeutil import ensure_utc

ET = ZoneInfo("America/New_York")

ENTRY_EVENTS = {"earnings", "material_agreement", "acquisition_disposition", "change_of_control",
                "reg_fd_disclosure", "other_event", "insider_purchase", "news"}
BLOCKING_EVENTS = {"bankruptcy", "restatement", "debt_acceleration", "delisting_notice",
                   "cybersecurity_incident", "impairment"}


def insider_purchase_usd(meta: dict[str, Any] | None) -> float:
    total = 0.0
    for t in (meta or {}).get("transactions") or []:
        if t.get("code") == "P":
            try:
                total += float(t.get("shares") or 0) * float(t.get("price") or 0)
            except (TypeError, ValueError):
                continue
    return total


def is_fresh(published: datetime, now: datetime, max_age_hours: float, prev_close: datetime | None) -> bool:
    """< max_age intraday, or published since the previous session close (evaluated at the open)."""
    published, now = ensure_utc(published), ensure_utc(now)
    if published > now:
        return False
    if now - published <= timedelta(hours=max_age_hours):
        return True
    return prev_close is not None and published >= ensure_utc(prev_close)


def window_reason(now: datetime, session_open: datetime | None, session_close: datetime | None, *,
                  trading_start_date, environment: str, kill_switch: bool, final_day=None,
                  final_day_cutoff_et: time = time(12, 0), open_buffer_min: int = 15, close_buffer_min: int = 30) -> str | None:
    """Why NEW entries are not allowed right now, or None if they are. Exits are never gated here."""
    now = ensure_utc(now)
    if kill_switch:
        return "kill_switch"
    if environment == "production" and now.astimezone(ET).date() < trading_start_date:
        return "before_trading_start_date"
    if session_open is None or session_close is None:
        return "market_closed_today"
    o, c = ensure_utc(session_open), ensure_utc(session_close)
    if not (o <= now < c):
        return "market_closed"
    if now < o + timedelta(minutes=open_buffer_min):
        return "opening_buffer"
    if now >= c - timedelta(minutes=close_buffer_min):
        return "closing_buffer"
    et = now.astimezone(ET)
    if final_day is not None and et.date() > final_day:
        return "pilot_ended"
    if final_day is not None and et.date() == final_day and et.time() >= final_day_cutoff_et:
        return "final_day_cutoff"
    return None


@dataclass
class PoolItem:
    id: int
    ticker: str
    eligible: bool | None
    ineligible_reason: str | None
    group: str
    published_at: datetime
    event_type: str | None
    source_id: int
    source_name: str
    source_kind: str
    trust: float
    headline: str
    summary: str | None
    body: str | None
    meta: dict[str, Any] = field(default_factory=dict)
    source_key: str = ""

    def as_row(self) -> dict[str, Any]:
        return {"id": self.id, "source_name": self.source_name, "trust": self.trust,
                "published_at": self.published_at, "event_type": self.event_type, "headline": self.headline,
                "summary": self.summary, "body": self.body, "meta": self.meta}


def load_pool(s: Session, *, since: datetime, until: datetime) -> list[PoolItem]:
    q = (select(NewsItem, NewsItemTicker, Source)
         .join(NewsItemTicker, NewsItemTicker.news_item_id == NewsItem.id)
         .join(Source, Source.id == NewsItem.source_id)
         .where(NewsItem.status == "accepted", NewsItem.scope == "company",
                NewsItem.published_at.is_not(None), NewsItem.published_at >= since, NewsItem.published_at <= until))
    out = []
    for ni, t, src in s.execute(q).all():
        out.append(PoolItem(
            id=ni.id, ticker=t.symbol, eligible=t.eligible, ineligible_reason=t.ineligible_reason,
            group=ni.dedup_group or f"g{ni.id}", published_at=ensure_utc(ni.published_at), event_type=ni.event_type,
            source_id=src.id, source_name=src.name, source_kind=src.kind, trust=float(src.trust_score),
            headline=ni.headline, summary=ni.summary, body=ni.body, meta=ni.meta or {}, source_key=src.key,
        ))
    return out


def load_macro(s: Session, *, since: datetime, until: datetime, limit: int = 5) -> list[dict[str, Any]]:
    q = (select(NewsItem, Source).join(Source, Source.id == NewsItem.source_id)
         .where(NewsItem.status == "accepted", NewsItem.scope == "macro", NewsItem.published_at.is_not(None),
                NewsItem.published_at >= since, NewsItem.published_at <= until)
         .order_by(NewsItem.published_at.desc()).limit(limit))
    return [{"source_name": src.name, "published_at": ensure_utc(ni.published_at), "headline": ni.headline}
            for ni, src in s.execute(q).all()]
