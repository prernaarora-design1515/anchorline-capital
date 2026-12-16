"""Stage 2: market context from the FREE Alpaca data plan (docs/M2_PLAN.md §2, DECISIONS 2026-12-09).

- Latest quote and trade: `feed=iex` (real-time on the free plan; IEX is ~2.5% of US volume, so it is a
  sanity check, not the whole market).
- Reference price at publish time: the 1-minute bar at or before `published_at`. Consolidated SIP bars
  when the publish time is more than 15 minutes ago (falls back to `delayed_sip` on 403), else IEX.
  The feed used is recorded.
- Price level and 20-day dollar volume come from the M1 `instruments` cache (SIP daily bars).
Read-only: market-data endpoints only, never the trading API.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Protocol

from anchorline.config import ALPACA_DATA_BASE_URL
from anchorline.news.http import FetchError, Fetcher
from anchorline.news.sources.alpaca_news import alpaca_headers
from anchorline.timeutil import ensure_utc

SIP_DELAY = timedelta(minutes=15)


def parse_ts(s: str | None) -> datetime | None:
    """Alpaca timestamps are RFC 3339 with up to nanoseconds; Python handles microseconds."""
    if not s:
        return None
    m = re.match(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d+)?(Z|[+-]\d{2}:\d{2})$", s.strip())
    if not m:
        return None
    frac = (m.group(2) or "")[:7]
    tz = "+00:00" if m.group(3) == "Z" else m.group(3)
    return datetime.fromisoformat(m.group(1) + frac + tz).astimezone(timezone.utc)


@dataclass
class MarketContext:
    symbol: str
    bid: float | None
    ask: float | None
    quote_time: datetime | None
    last: float | None
    last_time: datetime | None
    ref_price: float | None  # at publish time
    ref_time: datetime | None
    ref_feed: str | None
    spy_last: float | None
    spy_ref: float | None
    last_close: float | None = None
    adv20_usd: float | None = None
    priced_from: str | None = None  # "iex_ask" or "iex_last_trade" (risk.engine.price_anchor)

    @property
    def mid(self) -> float | None:
        return (self.bid + self.ask) / 2 if self.bid and self.ask else None

    @property
    def spread_bps(self) -> float | None:
        m = self.mid
        return (self.ask - self.bid) / m * 10_000 if m else None

    def quote_age_s(self, now: datetime) -> float | None:
        return (ensure_utc(now) - self.quote_time).total_seconds() if self.quote_time else None

    @property
    def move(self) -> float | None:
        return self.last / self.ref_price - 1 if self.last and self.ref_price else None

    @property
    def spy_move(self) -> float | None:
        return self.spy_last / self.spy_ref - 1 if self.spy_last and self.spy_ref else None

    @property
    def excess_move(self) -> float | None:
        if self.move is None:
            return None
        return self.move - (self.spy_move or 0.0)

    def view(self, now: datetime) -> dict:
        """What is stored and shown to the decision model (rounded, ISO times)."""
        d = {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in asdict(self).items()}
        d.update({
            "spread_bps": round(self.spread_bps, 1) if self.spread_bps is not None else None,
            "quote_age_s": round(self.quote_age_s(now), 1) if self.quote_age_s(now) is not None else None,
            "move_since_publish_pct": round(self.move * 100, 2) if self.move is not None else None,
            "spy_move_since_publish_pct": round(self.spy_move * 100, 2) if self.spy_move is not None else None,
            "excess_move_vs_spy_pct": round(self.excess_move * 100, 2) if self.excess_move is not None else None,
            "quote_feed": "iex",
        })
        if self.priced_from == "iex_last_trade":
            d["quote_note"] = ("IEX-only quote (about 2.5% of US volume): its bid/ask spread is not the real market "
                               "spread for this stock. Entry would be a limit order at the last trade + 0.2%.")
        return d


class MarketData(Protocol):
    def context(self, symbol: str, published_at: datetime, now: datetime) -> MarketContext: ...


class MarketDataError(RuntimeError):
    pass


class AlpacaMarketData:
    def __init__(self, settings, fetcher: Fetcher):
        self.s, self.f = settings, fetcher
        self.h = alpaca_headers(settings)
        self._bar_feeds = ["sip", "delayed_sip"]

    def _get(self, path: str, params: dict, name: str) -> dict:
        return self.f.get_json(f"{ALPACA_DATA_BASE_URL}{path}", params=params, headers=self.h, name=name)

    def _latest(self, sym: str) -> tuple[dict, dict]:
        q = self._get(f"/v2/stocks/{sym}/quotes/latest", {"feed": "iex"}, "alpaca.quote").get("quote") or {}
        t = self._get(f"/v2/stocks/{sym}/trades/latest", {"feed": "iex"}, "alpaca.trade").get("trade") or {}
        return q, t

    def quote(self, sym: str):
        """Latest IEX quote and trade for the M3 risk engine. Missing fields -> None -> no entry.
        A failed trade lookup only removes the last-trade fallback; the quote alone still works."""
        from anchorline.risk.engine import Quote

        q = self._get(f"/v2/stocks/{sym}/quotes/latest", {"feed": "iex"}, "alpaca.quote").get("quote") or {}
        try:
            t = self._get(f"/v2/stocks/{sym}/trades/latest", {"feed": "iex"}, "alpaca.trade").get("trade") or {}
        except FetchError:
            t = {}
        return Quote(bid=q.get("bp") or None, ask=q.get("ap") or None, time=parse_ts(q.get("t")),
                     last=float(t["p"]) if t.get("p") else None, last_time=parse_ts(t.get("t")))

    def _bar_at(self, sym: str, at: datetime, now: datetime) -> tuple[float | None, datetime | None, str | None]:
        at = ensure_utc(at)
        feeds = list(self._bar_feeds) if ensure_utc(now) - at > SIP_DELAY else ["iex"]
        params = {"timeframe": "1Min", "start": (at - timedelta(days=4)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                  "end": at.strftime("%Y-%m-%dT%H:%M:%SZ"), "limit": "1", "sort": "desc", "adjustment": "raw"}
        while feeds:
            feed = feeds[0]
            try:
                data = self._get(f"/v2/stocks/{sym}/bars", {**params, "feed": feed}, "alpaca.bars.1min")
            except FetchError as e:
                if e.status == 403 and len(feeds) > 1:
                    feeds.pop(0)
                    if feed in self._bar_feeds and len(self._bar_feeds) > 1:
                        self._bar_feeds.remove(feed)  # remember for the rest of the run
                    continue
                raise
            bars = data.get("bars") or []
            if not bars:
                return None, None, feed
            b = bars[-1] if len(bars) > 1 else bars[0]
            return float(b["c"]), parse_ts(b.get("t")), feed
        return None, None, None

    def context(self, symbol: str, published_at: datetime, now: datetime) -> MarketContext:
        try:
            q, t = self._latest(symbol)
            ref, ref_t, feed = self._bar_at(symbol, published_at, now)
            _, spy_t = self._latest("SPY")
            spy_ref, _, _ = self._bar_at("SPY", published_at, now)
        except FetchError as e:
            raise MarketDataError(str(e)) from e
        return MarketContext(
            symbol=symbol,
            bid=float(q["bp"]) if q.get("bp") else None, ask=float(q["ap"]) if q.get("ap") else None,
            quote_time=parse_ts(q.get("t")),
            last=float(t["p"]) if t.get("p") else None, last_time=parse_ts(t.get("t")),
            ref_price=ref, ref_time=ref_t, ref_feed=feed,
            spy_last=float(spy_t["p"]) if spy_t.get("p") else None, spy_ref=spy_ref,
        )


class FakeMarketData:
    """Scripted contexts for tests and the offline demo."""

    def __init__(self, contexts: dict[str, MarketContext] | None = None, fail: set[str] | None = None):
        self.contexts, self.fail, self.calls = contexts or {}, fail or set(), []

    def context(self, symbol: str, published_at: datetime, now: datetime) -> MarketContext:
        self.calls.append(symbol)
        if symbol in self.fail or symbol not in self.contexts:
            raise MarketDataError(f"no market data for {symbol}")
        return self.contexts[symbol]
