"""Helpers for M2 tests: seeded news DB, scripted fake Gemini, scripted market data."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from anchorline.db.models import NewsItem, NewsItemTicker, Source
from anchorline.signals.llm import LlmResponse
from anchorline.signals.market import FakeMarketData, MarketContext
from newshelp import make_db

NOW = datetime(2026, 12, 15, 16, 0, tzinfo=timezone.utc)  # 11:00 ET, Tuesday


def seed_sources(s):
    srcs = {
        "sec_8k": Source(key="sec_8k", name="SEC EDGAR 8-K", kind="filing", trust_prior=0.9, trust_score=0.9),
        "sec_form4": Source(key="sec_form4", name="SEC EDGAR Form 4", kind="filing", trust_prior=0.9, trust_score=0.9),
        "alpaca_benzinga": Source(key="alpaca_benzinga", name="Alpaca News (Benzinga)", kind="news_api",
                                  trust_prior=0.6, trust_score=0.6),
        "bls_releases": Source(key="bls_releases", name="BLS", kind="macro", trust_prior=0.95, trust_score=0.95),
    }
    s.add_all(srcs.values())
    s.flush()
    return srcs


class World:
    """An in-memory DB with sources and a helper to add news."""

    def __init__(self):
        self.sf = make_db()
        with self.sf() as s:
            self.src = {k: v.id for k, v in seed_sources(s).items()}
            s.commit()
        self.n = 0

    def add(self, ticker: str | None, *, source="sec_8k", headline="ACME files 8-K: Item 2.02 Results",
            summary="Quarterly revenue up 30%, guidance raised.", body=None, event="earnings", age_min=30,
            eligible: bool | None = True, reason=None, group=None, meta=None, scope="company") -> int:
        self.n += 1
        with self.sf() as s:
            ni = NewsItem(source_id=self.src[source], external_id=f"x{self.n}", url=f"https://example.test/{self.n}",
                          headline=headline, summary=summary, body=body, tickers={"symbols": [ticker] if ticker else []},
                          event_type=event, published_at=NOW - timedelta(minutes=age_min), fetched_at=NOW,
                          scope=scope, status="accepted", meta=meta or {})
            s.add(ni)
            s.flush()
            ni.dedup_group = group or f"g{ni.id}"
            if ticker:
                s.add(NewsItemTicker(news_item_id=ni.id, symbol=ticker, eligible=eligible, ineligible_reason=reason))
            s.commit()
            return ni.id


def ctx(symbol="ACME", *, bid=99.95, ask=100.05, last=100.0, ref=100.0, spy_last=500.0, spy_ref=500.0,
        quote_age_s=2, now=NOW) -> MarketContext:
    t = now - timedelta(seconds=quote_age_s)
    return MarketContext(symbol=symbol, bid=bid, ask=ask, quote_time=t, last=last, last_time=t, ref_price=ref,
                         ref_time=now - timedelta(minutes=30), ref_feed="sip", spy_last=spy_last, spy_ref=spy_ref)


def market(**per_symbol) -> FakeMarketData:
    return FakeMarketData({sym: c for sym, c in per_symbol.items()})


def decision_json(ticker="ACME", ids=None, *, action="buy", conviction=0.7, priced_in="no", conflicts=None,
                  skip_reason=None, **over) -> str:
    d = {"action": action, "ticker": ticker, "news_item_ids": ids or [1], "conviction": conviction,
         "catalyst": "earnings_beat",
         "thesis": "Revenue beat and raised guidance should drive follow-through buying over the next two sessions.",
         "invalidation": "Price closes below the pre-announcement level or guidance is walked back.",
         "planned_holding_days": 2, "stop_loss_pct": 4, "take_profit_pct": 8, "priced_in": priced_in,
         "conflicts": conflicts, "skip_reason": skip_reason}
    d.update(over)
    return json.dumps(d)


def triage_ok(payload: str, **over) -> str:
    items = json.loads(payload)["untrusted_items"]
    out = []
    for it in items:
        e = {"candidate_id": it["candidate_id"], "material": True, "direction": "up", "horizon_days": 2,
             "novelty": "new", "confidence": 0.8, "reason": "Earnings beat with raised guidance."}
        e.update(over.get(it["ticker"], {}))
        out.append(e)
    return json.dumps({"items": out})


class FakeLlm:
    """Scripted Gemini. `triage` / `decision` are callables (payload, model) -> text or an exception."""

    def __init__(self, triage: Callable[[str, str], Any] | None = None, decision: Callable[[str, str], Any] | None = None):
        self.triage = triage or (lambda p, m: triage_ok(p))
        self.decision = decision or (lambda p, m: decision_json(ids=[json.loads(p)["untrusted_items"][-1]["id"]],
                                                                ticker=json.loads(p)["ticker"]))
        self.calls: list[dict] = []

    def generate_json(self, *, model, system, payload, schema, max_output_tokens, timeout_s) -> LlmResponse:
        role = "triage" if json.loads(payload)["task"] == "triage" else "decision"
        self.calls.append({"role": role, "model": model, "system": system, "payload": payload, "schema": schema})
        out = (self.triage if role == "triage" else self.decision)(payload, model)
        if isinstance(out, BaseException):
            raise out
        return LlmResponse(text=out, input_tokens=1200, output_tokens=150, thoughts_tokens=300)
