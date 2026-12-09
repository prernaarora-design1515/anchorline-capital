"""Ingestion orchestrator: fetch every source independently, validate, map tickers, dedup, store.

One source failing (network, HTTP error, malformed feed) is recorded against that source only;
the others still run. Each source is committed in its own transaction.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, sessionmaker

from anchorline.config import IngestSettings
from anchorline.db.models import NewsItem, NewsItemTicker, SourceFetchRun
from anchorline.db.models import Source as SourceRow
from anchorline.log import get_logger
from anchorline.news.dedup import content_hash, find_group
from anchorline.news.eligibility import EligibilityChecker, Verdict
from anchorline.news.http import Fetcher
from anchorline.news.models import RawItem
from anchorline.news.seed import seed_sources
from anchorline.news.sources import ALL_SOURCES, FetchContext, Source
from anchorline.news.tickers import CIK_CACHE, CikMapCache, valid_symbol
from anchorline.news.urls import canonical_url
from anchorline.timeutil import ensure_utc, utcnow

log = get_logger("anchorline.ingest")


@dataclass
class SourceReport:
    key: str
    status: str  # ok | failed | skipped
    seen: int = 0
    new: int = 0
    dup: int = 0
    rejected: int = 0
    malformed: int = 0
    deferred: int = 0
    error: str | None = None
    reject_reasons: dict[str, int] = field(default_factory=dict)


def validate_time(item: RawItem, now: datetime, s: IngestSettings) -> str | None:
    if item.published_at is None:
        return "no_timestamp"
    p = ensure_utc(item.published_at)
    if p > now + timedelta(minutes=s.ingest_future_skew_minutes):
        return "future_timestamp"
    if p < now - timedelta(hours=s.ingest_max_age_hours):
        return "stale"
    return None


def run_ingest(
    session_factory: sessionmaker,
    settings: IngestSettings,
    *,
    only: list[str] | None = None,
    force: bool = False,
    fetcher: Fetcher | None = None,
    now: datetime | None = None,
    sources: list[Source] | None = None,
    cik_cache: CikMapCache | None = None,
) -> list[SourceReport]:
    now = now or utcnow()
    fetcher = fetcher or Fetcher(user_agent=settings.edgar_user_agent, timeout=settings.http_timeout_seconds,
                                 attempts=settings.http_retry_attempts)
    cik_cache = cik_cache or CIK_CACHE
    srcs = sources if sources is not None else [cls() for cls in ALL_SOURCES]
    if only:
        srcs = [s for s in srcs if s.key in only]
    with session_factory() as s:
        seed_sources(s)
        s.commit()

    reports = []
    for src in srcs:
        rep = _run_one(session_factory, settings, src, fetcher, now, force, cik_cache)
        log.info("ingest_source", source=src.key, status=rep.status, seen=rep.seen, new=rep.new, dup=rep.dup,
                 rejected=rep.rejected, malformed=rep.malformed, error=rep.error)
        reports.append(rep)
    return reports


def _run_one(sf, settings, src: Source, fetcher, now, force, cik_cache) -> SourceReport:
    with sf() as s:
        row = s.scalar(select(SourceRow).where(SourceRow.key == src.key))
        if not row.enabled:
            return SourceReport(src.key, "skipped", error="disabled")
        if src.needs_alpaca_keys and not settings.has_alpaca_keys:
            s.add(SourceFetchRun(source_id=row.id, started_at=now, finished_at=now, ok=False, skipped=True,
                                 error="skipped: no Alpaca credentials"))
            s.commit()
            return SourceReport(src.key, "skipped", error="skipped: no Alpaca credentials")
        if not force and row.last_attempt_at is not None:
            wait = timedelta(seconds=src.min_interval_seconds) - (now - ensure_utc(row.last_attempt_at))
            if wait > timedelta(0):
                return SourceReport(src.key, "skipped", error=f"polled recently; next poll in {int(wait.total_seconds())} s")
        source_id = row.id
        rep = SourceReport(src.key, "ok")
        run = SourceFetchRun(source_id=source_id, started_at=utcnow(), ok=False, skipped=False)

        def known(key: str, external_id: str) -> bool:
            return s.scalar(select(NewsItem.id).where(NewsItem.source_id == source_id,
                                                      NewsItem.external_id == external_id).limit(1)) is not None

        ctx = FetchContext(settings=settings, fetcher=fetcher, now=now,
                           since=now - timedelta(hours=settings.ingest_max_age_hours), known=known)
        try:
            result = src.fetch(ctx)
            rep.malformed = result.malformed
            rep.deferred = result.deferred
            _store(s, settings, source_id, src.kind, result.items, rep, now, fetcher, cik_cache)
            row.last_attempt_at = now
            row.last_ok_at = now
            row.consecutive_failures = 0
            row.last_items_new = rep.new
            run.ok = True
            _fill_run(run, rep)
            s.add(run)
            s.commit()
            return rep
        except Exception as e:  # noqa: BLE001 - isolate this source
            s.rollback()
            err = f"{type(e).__name__}: {str(e)[:400]}"
    # Record the failure in a fresh transaction.
    with sf() as s:
        row = s.get(SourceRow, source_id)
        row.last_attempt_at = now
        row.last_error_at = now
        row.last_error = err
        row.consecutive_failures = (row.consecutive_failures or 0) + 1
        s.add(SourceFetchRun(source_id=source_id, started_at=run.started_at, finished_at=utcnow(), ok=False,
                             skipped=False, error=err))
        s.commit()
    return SourceReport(src.key, "failed", error=err)


def _fill_run(run: SourceFetchRun, rep: SourceReport) -> None:
    run.finished_at = utcnow()
    run.items_seen, run.items_new, run.items_dup = rep.seen, rep.new, rep.dup
    run.items_rejected, run.items_malformed = rep.rejected, rep.malformed


def _store(s: Session, settings, source_id: int, src_kind: str, items: list[RawItem], rep: SourceReport, now, fetcher, cik_cache) -> None:
    staged: list[tuple[NewsItem, list[str], dict[str, str]]] = []
    cik_map = None
    for it in items:
        rep.seen += 1
        curl = canonical_url(it.url)
        exists = s.scalar(
            select(NewsItem.id).where(
                NewsItem.source_id == source_id,
                or_(NewsItem.external_id == it.external_id, NewsItem.url == it.url, NewsItem.canonical_url == curl),
            ).limit(1)
        )
        if exists is not None:
            rep.dup += 1
            continue
        reason = validate_time(it, now, settings)

        symbols: list[str] = []
        sym_cik: dict[str, str] = {}
        dropped: list[str] = []
        meta = dict(it.meta)
        if it.scope == "company":
            for sym in it.tickers:
                (symbols if valid_symbol(sym) else dropped).append(sym)
            if it.ciks:
                if cik_map is None:
                    cik_map = cik_cache.get(fetcher)
                mapped = [lst.ticker for c in it.ciks for lst in cik_map.tickers_for(c)]
                if symbols and mapped and not set(symbols) & set(mapped):
                    meta["ticker_mismatch"] = {"filing": symbols, "sec_map": mapped}
                for c in it.ciks:
                    for lst in cik_map.tickers_for(c):
                        sym_cik[lst.ticker] = c
                        if lst.ticker not in symbols:
                            (symbols if valid_symbol(lst.ticker) else dropped).append(lst.ticker)
            if dropped:
                meta["dropped_symbols"] = dropped
            if reason is None and not symbols:
                reason = "no_listed_ticker"

        ni = NewsItem(
            source_id=source_id, external_id=it.external_id[:200], url=it.url, canonical_url=curl,
            headline=it.headline, summary=it.summary, body=it.body, tickers={"symbols": symbols},
            event_type=it.event_type, published_at=it.published_at, published_at_raw=(it.published_raw or "")[:64] or None,
            fetched_at=now, raw=it.raw, meta=meta, scope=it.scope,
            status="rejected" if reason else "accepted", reject_reason=reason,
            content_hash=content_hash(it.headline, it.summary, it.body),
        )
        s.add(ni)
        s.flush()
        if reason:
            rep.rejected += 1
            rep.reject_reasons[reason] = rep.reject_reasons.get(reason, 0) + 1
        else:
            rep.new += 1
            staged.append((ni, symbols, sym_cik))

    # Eligibility in one batch per source (bars are fetched for many symbols per request).
    all_syms = {sym for _, syms, _ in staged for sym in syms}
    verdicts: dict[str, Verdict] = {}
    if all_syms:
        ciks = {k: v for _, _, m in staged for k, v in m.items()}
        verdicts = EligibilityChecker(settings, fetcher, s, now.date(), now).check(all_syms, ciks)
    for ni, syms, sym_cik in staged:
        for sym in syms:
            v = verdicts.get(sym, Verdict(None, "unverified"))
            s.add(NewsItemTicker(news_item_id=ni.id, symbol=sym, cik=sym_cik.get(sym), eligible=v.eligible,
                                 ineligible_reason=v.reason))
        s.flush()
        ni.dedup_group = find_group(s, ni, syms, is_filing=src_kind == "filing") or f"g{ni.id}"
        s.flush()
