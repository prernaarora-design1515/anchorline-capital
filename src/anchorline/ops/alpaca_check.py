"""Verify the Alpaca paper account read-only, test the news endpoint, and re-check stored tickers.

Places no orders: the account is read through BrokerReader (no order methods); assets, bars and
news are plain GETs.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from anchorline.config import IngestSettings, assert_paper
from anchorline.db.models import NewsItemTicker
from anchorline.news.eligibility import EligibilityChecker, Verdict
from anchorline.news.http import Fetcher
from anchorline.news.sources.alpaca_news import NEWS_URL, alpaca_headers
from anchorline.timeutil import utcnow


def account_summary(settings: IngestSettings) -> str:
    from anchorline.broker.alpaca import BrokerReader, build_trading_client

    assert_paper(settings.alpaca_base_url)
    r = BrokerReader(build_trading_client(settings), attempts=settings.http_retry_attempts)
    a = r.account()
    status = str(getattr(a, "status", "?")).split(".")[-1]
    try:
        cfg = r.account_configuration()
        cfg_s = f"no_shorting={cfg.no_shorting} max_margin_multiplier={cfg.max_margin_multiplier}"
    except Exception as e:  # noqa: BLE001
        cfg_s = f"configuration unreadable ({type(e).__name__})"
    blocked = bool(getattr(a, "trading_blocked", False) or getattr(a, "account_blocked", False))
    return (f"authenticated; status={status} blocked={blocked} equity={a.equity} cash={a.cash} "
            f"buying_power={a.buying_power}; {cfg_s}")


def news_probe(settings: IngestSettings, fetcher: Fetcher, limit: int = 5) -> list[dict]:
    data = fetcher.get_json(NEWS_URL, params={"limit": str(limit), "sort": "desc"}, headers=alpaca_headers(settings),
                            name="alpaca.news.probe")
    return [{"id": n.get("id"), "created_at": n.get("created_at"), "symbols": n.get("symbols"),
             "headline": n.get("headline"), "url": n.get("url")} for n in data.get("news", [])]


def recheck_tickers(sf: sessionmaker, settings: IngestSettings, fetcher: Fetcher,
                    now: datetime | None = None) -> tuple[Counter, list[str]]:
    """Verify every stored ticker that is not yet verified, and write the verdict onto its rows."""
    now = now or utcnow()
    with sf() as s:
        rows = s.execute(select(NewsItemTicker.symbol, NewsItemTicker.cik)
                         .where(NewsItemTicker.ineligible_reason == "unverified")).all()
        symbols = {r.symbol for r in rows}
        ciks = {r.symbol: r.cik for r in rows if r.cik}
        verdicts: dict[str, Verdict] = EligibilityChecker(settings, fetcher, s, now.date(), now).check(symbols, ciks)
        for t in s.scalars(select(NewsItemTicker).where(NewsItemTicker.symbol.in_(symbols))).all():
            v = verdicts.get(t.symbol)
            if v is not None:
                t.eligible, t.ineligible_reason = v.eligible, v.reason
        s.commit()
    counts = Counter("eligible" if v.eligible else (v.reason or "unknown") for v in verdicts.values())
    eligible = sorted(sym for sym, v in verdicts.items() if v.eligible)
    return counts, eligible
