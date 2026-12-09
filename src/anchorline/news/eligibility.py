"""Is a ticker a liquid, tradable US stock? Read-only Alpaca calls; cached one row per symbol per day.

Rules (thresholds from settings, approved in the M1 plan):
- Alpaca asset: class us_equity, status active, tradable.
- Listed on NYSE, NASDAQ, AMEX, ARCA or BATS (no OTC).
- Not a warrant, unit, right or preferred share.
- Last daily close >= MIN_PRICE_USD and 20-day average dollar volume >= MIN_ADV20_USD.
Without Alpaca keys every symbol is `eligible=None, reason='unverified'`: never treated as tradable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from anchorline.config import ALPACA_DATA_BASE_URL, PAPER_BASE_URL, IngestSettings, assert_paper
from anchorline.db.models import Instrument
from anchorline.news.http import FetchError, Fetcher
from anchorline.news.sources.alpaca_news import alpaca_headers
from anchorline.news.tickers import valid_symbol

ALLOWED_EXCHANGES = {"NYSE", "NASDAQ", "AMEX", "ARCA", "BATS", "NYSEARCA"}
DERIVATIVE_NAME_RE = re.compile(r"\b(warrants?|units?|rights?|preferred|depositary shares? representing)\b", re.I)
BARS_URL = f"{ALPACA_DATA_BASE_URL}/v2/stocks/bars"
ADV_DAYS = 20
MIN_BARS = 10


@dataclass
class Verdict:
    eligible: bool | None
    reason: str | None


def rule_check(asset: dict | None, bars: list[dict], min_price: float, min_adv: float) -> tuple[Verdict, Decimal | None, Decimal | None]:
    """Pure function: apply the eligibility rules to an Alpaca asset and its daily bars."""
    if asset is None:
        return Verdict(False, "not_found_at_alpaca"), None, None
    if asset.get("class") != "us_equity":
        return Verdict(False, "not_us_equity"), None, None
    if asset.get("status") != "active":
        return Verdict(False, "inactive"), None, None
    if not asset.get("tradable"):
        return Verdict(False, "not_tradable"), None, None
    if (asset.get("exchange") or "").upper() not in ALLOWED_EXCHANGES:
        return Verdict(False, "otc_or_unlisted"), None, None
    if DERIVATIVE_NAME_RE.search(asset.get("name") or ""):
        return Verdict(False, "derivative_security"), None, None
    good = [b for b in bars if isinstance(b, dict) and b.get("c") is not None and b.get("v") is not None]
    if len(good) < MIN_BARS:
        return Verdict(False, "insufficient_price_history"), None, None
    last = good[-ADV_DAYS:]
    close = Decimal(str(good[-1]["c"]))
    adv = sum(Decimal(str(b["c"])) * Decimal(str(b["v"])) for b in last) / len(last)
    adv = adv.quantize(Decimal("0.01"))
    if close < Decimal(str(min_price)):
        return Verdict(False, "price_below_min"), close, adv
    if adv < Decimal(str(min_adv)):
        return Verdict(False, "adv_below_min"), close, adv
    return Verdict(True, None), close, adv


class EligibilityChecker:
    def __init__(self, settings: IngestSettings, fetcher: Fetcher, session: Session, today: date, now: datetime):
        self.s = settings
        self.f = fetcher
        self.session = session
        self.today = today
        self.now = now

    def check(self, symbols: set[str], ciks: dict[str, str] | None = None) -> dict[str, Verdict]:
        ciks = ciks or {}
        out: dict[str, Verdict] = {}
        todo: list[str] = []
        for sym in sorted(symbols):
            if not valid_symbol(sym):
                out[sym] = Verdict(False, "invalid_symbol")
                continue
            cached = self.session.scalar(select(Instrument).where(Instrument.symbol == sym, Instrument.as_of == self.today))
            if cached is not None and cached.reason != "unverified":
                out[sym] = Verdict(cached.eligible, cached.reason)
            else:
                todo.append(sym)
        if not todo:
            return out
        if not self.s.has_alpaca_keys:
            for sym in todo:
                out[sym] = Verdict(None, "unverified")
            return out

        assert_paper(self.s.alpaca_base_url)  # rule 1: asset lookups only ever go to the paper host
        headers = alpaca_headers(self.s)
        assets: dict[str, dict | None] = {}
        for sym in todo:
            try:
                assets[sym] = self.f.get_json(f"{PAPER_BASE_URL}/v2/assets/{sym}", headers=headers, name="alpaca.asset")
            except FetchError as e:
                if e.status == 404:
                    assets[sym] = None
                else:
                    raise
        bars = self._bars([s for s, a in assets.items() if a is not None], headers)
        for sym in todo:
            a = assets[sym]
            v, close, adv = rule_check(a, bars.get(sym, []), self.s.min_price_usd, self.s.min_adv20_usd)
            out[sym] = v
            self.session.add(Instrument(
                symbol=sym, as_of=self.today, cik=ciks.get(sym), name=(a or {}).get("name"),
                exchange=(a or {}).get("exchange"), asset_class=(a or {}).get("class"), status=(a or {}).get("status"),
                alpaca_tradable=(a or {}).get("tradable"), last_close=close, adv20_usd=adv,
                eligible=v.eligible, reason=v.reason, checked_at=self.now,
            ))
        self.session.flush()
        return out

    # Free (Basic) plan: SIP history is allowed when `end` is >= 15 min old (docs.alpaca.markets
    # about-market-data-api, "latest 15 minutes" restriction). If the account is refused SIP (403),
    # try `delayed_sip`. IEX is deliberately NOT a fallback: it is ~2.5% of market volume, so the
    # dollar-volume filter would be meaningless. If no consolidated feed works, symbols stay unverified.
    BAR_FEEDS = ("sip", "delayed_sip")

    def _bars(self, symbols: list[str], headers: dict[str, str]) -> dict[str, list[dict]]:
        """Daily consolidated bars for ~6 weeks."""
        out: dict[str, list[dict]] = {}
        end = (self.now - timedelta(minutes=20)).strftime("%Y-%m-%dT%H:%M:%SZ")
        start = (self.now - timedelta(days=45)).strftime("%Y-%m-%dT%H:%M:%SZ")
        feeds = list(getattr(self, "_feeds", self.BAR_FEEDS))
        for i in range(0, len(symbols), 50):
            chunk = symbols[i : i + 50]
            token = None
            for _ in range(10):
                params = {"symbols": ",".join(chunk), "timeframe": "1Day", "start": start, "end": end,
                          "feed": feeds[0], "adjustment": "raw", "limit": "10000"}
                if token:
                    params["page_token"] = token
                try:
                    data = self.f.get_json(BARS_URL, params=params, headers=headers, name="alpaca.bars")
                except FetchError as e:
                    if e.status == 403 and len(feeds) > 1:
                        feeds.pop(0)  # subscription does not cover this feed; try the next one
                        self._feeds = tuple(feeds)
                        token = None
                        continue
                    raise
                for sym, bs in (data.get("bars") or {}).items():
                    out.setdefault(sym, []).extend(bs or [])
                token = data.get("next_page_token")
                if not token:
                    break
        return out
