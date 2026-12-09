"""Cross-source story grouping. Deterministic and deliberately conservative.

An accepted item joins an existing story group when ANY of:
  (a) same content_hash;
  (b) it mentions an SEC accession number that is another item's external_id, or the same canonical URL;
  (c) it shares a ticker with an item published within 12 h, and their headline word sets overlap
      (Jaccard) by at least 0.6. Rule (c) never pairs two regulatory filings: each filing has its own
      accession number and is its own event (e.g. several officers' Form 4s on one day).
Otherwise it starts its own group. Every item keeps its own row and URL.
"""

from __future__ import annotations

import hashlib
import re
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from anchorline.db.models import NewsItem, NewsItemTicker
from anchorline.db.models import Source as SourceRow
from anchorline.news.sources.edgar import ACCESSION_RE

WINDOW = timedelta(hours=12)
JACCARD_MIN = 0.6
_STOP = {
    "the", "and", "for", "with", "from", "that", "this", "into", "its", "are", "was", "has", "have", "will",
    "after", "over", "says", "said", "inc", "corp", "co", "ltd", "plc", "company", "shares", "stock",
}


def words(text: str | None) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) > 2 and w not in _STOP}


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def content_hash(headline: str | None, summary: str | None, body: str | None) -> str:
    """Same headline words AND the same summary/body text. The summary is included so two different
    filings with identical synthetic headlines (their summaries carry the accession number) stay apart."""
    text = re.sub(r"\s+", " ", f"{summary or ''}\n{body or ''}".lower()).strip()[:5000]
    norm = " ".join(sorted(words(headline))) + "\n" + text
    return hashlib.sha256(norm.encode()).hexdigest()


def find_group(session: Session, item: NewsItem, tickers: list[str], *, is_filing: bool = False) -> str | None:
    """Return an existing dedup_group this item belongs to, or None."""
    accepted = (NewsItem.status == "accepted", NewsItem.id != item.id, NewsItem.dedup_group.is_not(None))
    # (a) identical content
    g = session.scalar(select(NewsItem.dedup_group).where(*accepted, NewsItem.content_hash == item.content_hash).limit(1))
    if g:
        return g
    # (b) same filing referenced, or same canonical URL from a different source
    text = " ".join(filter(None, [item.url, item.summary, item.body]))
    accs = set(ACCESSION_RE.findall(text))
    if accs:
        g = session.scalar(select(NewsItem.dedup_group).where(*accepted, NewsItem.external_id.in_(accs)).limit(1))
        if g:
            return g
    if item.canonical_url:
        g = session.scalar(select(NewsItem.dedup_group).where(*accepted, NewsItem.canonical_url == item.canonical_url).limit(1))
        if g:
            return g
    # (c) shared ticker + close in time + similar headline
    if tickers and item.published_at is not None:
        mine = words(item.headline)
        q = (
            select(NewsItem.dedup_group, NewsItem.headline)
            .join(NewsItemTicker, NewsItemTicker.news_item_id == NewsItem.id)
            .join(SourceRow, SourceRow.id == NewsItem.source_id)
        )
        if is_filing:
            q = q.where(SourceRow.kind != "filing")
        rows = session.execute(
            q.where(
                *accepted,
                NewsItemTicker.symbol.in_(tickers),
                NewsItem.published_at >= item.published_at - WINDOW,
                NewsItem.published_at <= item.published_at + WINDOW,
            )
        ).all()
        best = max(rows, key=lambda r: jaccard(mine, words(r.headline)), default=None)
        if best is not None and jaccard(mine, words(best.headline)) >= JACCARD_MIN:
            return best.dedup_group
    return None
