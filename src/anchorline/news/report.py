"""Plain-text views of ingestion results for the CLI."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from anchorline.db.models import NewsItem, NewsItemTicker, SourceFetchRun
from anchorline.db.models import Source as SourceRow
from anchorline.news.ingest import SourceReport
from anchorline.timeutil import fmt_triple


def format_reports(reports: list[SourceReport]) -> str:
    lines = [f"{'source':16} {'status':8} {'seen':>5} {'new':>5} {'dup':>5} {'rej':>5} {'bad':>5}  note",
             "-" * 90]
    for r in reports:
        note = r.error or (", ".join(f"{k}={v}" for k, v in sorted(r.reject_reasons.items())) or "")
        if r.deferred:
            note = (note + f"; deferred to next run={r.deferred}").lstrip("; ")
        lines.append(f"{r.key:16} {r.status:8} {r.seen:>5} {r.new:>5} {r.dup:>5} {r.rejected:>5} {r.malformed:>5}  {note}")
    lines.append("-" * 90)
    lines.append("rej = rejected and stored with a reason; bad = malformed entries skipped. Orders placed: 0.")
    return "\n".join(lines)


def format_sample(sf: sessionmaker, n: int) -> str:
    with sf() as s:
        items = s.scalars(
            select(NewsItem).where(NewsItem.status == "accepted").order_by(NewsItem.published_at.desc()).limit(n)
        ).all()
        keys = dict(s.execute(select(SourceRow.id, SourceRow.key)).all())
        out = [f"Newest {len(items)} accepted items:"]
        for it in items:
            tick = s.execute(select(NewsItemTicker.symbol, NewsItemTicker.eligible, NewsItemTicker.ineligible_reason)
                             .where(NewsItemTicker.news_item_id == it.id)).all()
            ts = fmt_triple(it.published_at)
            tickers = ", ".join(f"{t.symbol}({'eligible' if t.eligible else (t.ineligible_reason or 'no')})" for t in tick) or "-"
            out.append(
                f"- [{keys.get(it.source_id)}] {it.headline[:110]}\n"
                f"    published {ts['utc']} | {ts['ist']} | {ts['et']}\n"
                f"    event={it.event_type} scope={it.scope} group={it.dedup_group} tickers={tickers}\n"
                f"    {it.url}"
            )
        return "\n".join(out)


def format_sources(sf: sessionmaker) -> str:
    with sf() as s:
        rows = s.scalars(select(SourceRow).order_by(SourceRow.id)).all()
        out = [f"{'key':16} {'prior':>6} {'score':>6} {'accepted':>8} {'rejected':>8} {'fails':>5}  last ok (IST)            last error",
               "-" * 120]
        for r in rows:
            acc = s.scalar(select(func.count()).where(NewsItem.source_id == r.id, NewsItem.status == "accepted"))
            rej = s.scalar(select(func.count()).where(NewsItem.source_id == r.id, NewsItem.status == "rejected"))
            runs = s.scalar(select(func.count()).where(SourceFetchRun.source_id == r.id))
            ok = fmt_triple(r.last_ok_at)["ist"] or "never"
            out.append(f"{r.key:16} {float(r.trust_prior):>6.2f} {float(r.trust_score):>6.2f} {acc:>8} {rej:>8} "
                       f"{r.consecutive_failures or 0:>5}  {ok:24} {(r.last_error or '')[:60]}  ({runs} runs)")
        return "\n".join(out)
