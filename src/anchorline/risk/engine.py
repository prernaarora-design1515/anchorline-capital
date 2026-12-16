"""Deterministic risk engine: approves, resizes or rejects every proposed buy. No LLM, no I/O.

Every check is evaluated (not short-circuited) and returned with its value and limit, so the stored
record shows exactly why a proposal passed, shrank or failed. The size is the smallest of:
target size (8%), hard cap (10%), risk budget (equity x risk% / stop%), cash above the 10% floor
after open buy orders, and room left in the sector. Whole shares only.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_DOWN, ROUND_HALF_UP, ROUND_UP, Decimal

from anchorline.risk.policy import Policy


def round_price(x: float, *, mode: str = "nearest") -> Decimal:
    """Alpaca price precision: 2 decimals at >= $1, 4 decimals below $1 (sub-penny is rejected)."""
    q = Decimal("0.01") if x >= 1 else Decimal("0.0001")
    rounding = {"nearest": ROUND_HALF_UP, "down": ROUND_DOWN, "up": ROUND_UP}[mode]
    return Decimal(str(x)).quantize(q, rounding=rounding)


@dataclass(frozen=True)
class Proposal:
    decision_id: int
    ticker: str
    score: float
    reference_price: float
    stop_loss_pct: float
    take_profit_pct: float
    created_at: datetime
    has_linkable_news: bool  # rule 2/8: headline, source, URL, publish time all stored
    eligible: bool | None
    last_close: float | None
    adv20_usd: float | None
    sector: str | None
    mode: str = "live"
    source_keys: tuple[str, ...] = ()  # sources of the supporting news (M6 source bans)


@dataclass(frozen=True)
class Quote:
    bid: float | None
    ask: float | None
    time: datetime | None
    last: float | None = None  # latest trade (same IEX feed)
    last_time: datetime | None = None


@dataclass(frozen=True)
class PriceAnchor:
    """The price an entry is sized and limited from, and why it is (or is not) usable."""
    price: float | None
    source: str | None  # "iex_ask" | "iex_last_trade" | None
    present: bool
    fresh: bool
    age_s: float | None
    max_age_s: float
    spread_bps: float | None
    spread_ok: bool


def price_anchor(bid, ask, quote_time, last, last_time, now: datetime, *, max_spread_bps: float,
                 max_quote_age_s: float, max_trade_age_s: float, allow_last_trade: bool) -> PriceAnchor:
    """Free data plan: quotes come from IEX alone (~2.5% of US volume), whose best bid/offer is often far
    wider than the real market (14-15 Dec: median 5% on names like ABBV, AVGO, COST, real spread ~0.05%).
    Normal case: a fresh, tight IEX quote -> price from the ask. When ONLY the IEX spread is too wide, price
    from the latest IEX trade instead, if that trade is fresh and lies inside the IEX bid/ask. The entry is a
    LIMIT order at that price + the small offset, so it can never pay more than the last real trade + offset:
    if the real market is higher it does not fill and is cancelled. Anything else: no price, no entry."""
    book = bool(bid and ask and bid > 0 and ask >= bid and quote_time)
    spread = (ask - bid) / ((ask + bid) / 2) * 10_000 if book else None
    qage = max(0.0, (now - quote_time).total_seconds()) if quote_time else None  # small clock skew -> 0
    if book and qage <= max_quote_age_s and spread <= max_spread_bps:
        return PriceAnchor(float(ask), "iex_ask", True, True, round(qage, 1), max_quote_age_s, round(spread, 1), True)
    tage = max(0.0, (now - last_time).total_seconds()) if last_time else None
    if (allow_last_trade and book and spread > max_spread_bps and last and last > 0 and tage is not None
            and tage <= max_trade_age_s and qage <= max_trade_age_s and bid <= last <= ask):
        return PriceAnchor(float(last), "iex_last_trade", True, True, round(tage, 1), max_trade_age_s,
                           round(spread, 1), True)
    return PriceAnchor(None, None, book, qage is not None and qage <= max_quote_age_s,
                       None if qage is None else round(qage, 1), max_quote_age_s,
                       None if spread is None else round(spread, 1), spread is not None and spread <= max_spread_bps)


@dataclass
class Book:
    """The account as the broker reports it, plus orders we have sent but the broker may not show yet."""

    equity: float
    cash: float
    last_equity: float  # equity at the previous close (daily loss breaker)
    peak_equity: float  # highest equity seen since the pilot started (drawdown breaker)
    positions: dict[str, float] = field(default_factory=dict)  # symbol -> market value
    open_buy_notional: dict[str, float] = field(default_factory=dict)  # symbol -> qty x limit of working buys
    sectors: dict[str, str] = field(default_factory=dict)
    buys_today: int = 0
    account_blocked: bool = False
    shorting_enabled: bool | None = None


@dataclass(frozen=True)
class Gates:
    now: datetime
    kill_switch: bool
    window_reason: str | None  # None = entry window open
    dry_run: bool = False


@dataclass
class RiskResult:
    verdict: str  # approved | resized | rejected
    qty: int
    limit_price: Decimal | None
    stop_price: Decimal | None
    take_profit_price: Decimal | None
    reasons: list[str]
    checks: list[dict]
    binding: str | None = None

    def as_dict(self) -> dict:
        return {"verdict": self.verdict, "qty": self.qty, "binding": self.binding, "reasons": self.reasons,
                "limit_price": str(self.limit_price) if self.limit_price is not None else None,
                "stop_price": str(self.stop_price) if self.stop_price is not None else None,
                "take_profit_price": str(self.take_profit_price) if self.take_profit_price is not None else None,
                "checks": self.checks}


def _sector_key(sym: str, book: Book, fallback: str | None) -> str:
    return book.sectors.get(sym) or fallback or "unknown"


def evaluate(p: Proposal, q: Quote, book: Book, g: Gates, pol: Policy) -> RiskResult:
    checks: list[dict] = []
    reasons: list[str] = []

    def check(name: str, ok: bool, value=None, limit=None) -> None:
        checks.append({"name": name, "ok": bool(ok), "value": value, "limit": limit})
        if not ok:
            reasons.append(name)

    eq = book.equity
    # --- gates: anything here blocks entries (exits are never evaluated by this function) ---
    check("mode_live", p.mode == "live", p.mode, "live")
    check("kill_switch_off", not g.kill_switch, g.kill_switch, False)
    check("entries_enabled", pol.entries_enabled, pol.entries_enabled, True)
    check("entry_window_open", g.window_reason is None, g.window_reason, None)
    check("account_not_blocked", not book.account_blocked, book.account_blocked, False)
    check("shorting_disabled", book.shorting_enabled is not True, book.shorting_enabled, "False/unknown")
    check("equity_positive", eq > 0, eq, ">0")
    check("linkable_news_reason", p.has_linkable_news, p.has_linkable_news, True)
    check("ticker_eligible", p.eligible is True, p.eligible, True)
    # --- squad conditions (M6): bans and allow-lists from authenticated email ---
    check("ticker_not_banned", p.ticker not in pol.banned_tickers, p.ticker, list(pol.banned_tickers))
    check("ticker_allowed", not pol.allowed_tickers or p.ticker in pol.allowed_tickers, p.ticker,
          list(pol.allowed_tickers) or "any")
    p_sector = _sector_key(p.ticker, book, p.sector)
    check("sector_not_banned", p_sector not in pol.banned_sectors, p_sector, list(pol.banned_sectors))
    check("sector_allowed", not pol.allowed_sectors or p_sector in pol.allowed_sectors, p_sector,
          list(pol.allowed_sectors) or "any")
    check("source_not_banned", not pol.banned_sources or any(k not in pol.banned_sources for k in p.source_keys),
          list(p.source_keys), list(pol.banned_sources))
    check("score_threshold", p.score >= pol.min_score, round(p.score, 4), pol.min_score)
    age_min = (g.now - p.created_at).total_seconds() / 60
    check("proposal_fresh", 0 <= age_min <= pol.max_proposal_age_min, round(age_min, 1), pol.max_proposal_age_min)
    check("min_price", (p.last_close or 0) >= pol.min_price_usd, p.last_close, pol.min_price_usd)
    check("min_liquidity_adv20", (p.adv20_usd or 0) >= pol.min_adv20_usd, p.adv20_usd, pol.min_adv20_usd)
    check("stop_loss_in_range", pol.stop_loss_pct_min <= p.stop_loss_pct <= pol.stop_loss_pct_max,
          p.stop_loss_pct, [pol.stop_loss_pct_min, pol.stop_loss_pct_max])
    check("take_profit_above_stop", p.take_profit_pct > p.stop_loss_pct, p.take_profit_pct, f">{p.stop_loss_pct}")
    # --- circuit breakers ---
    day_loss = (book.last_equity - eq) / book.last_equity * 100 if book.last_equity > 0 else 0.0
    check("daily_loss_breaker", day_loss < pol.daily_loss_stop_pct, round(day_loss, 3), pol.daily_loss_stop_pct)
    dd = (book.peak_equity - eq) / book.peak_equity * 100 if book.peak_equity > 0 else 0.0
    check("drawdown_breaker", dd < pol.drawdown_stop_pct, round(dd, 3), pol.drawdown_stop_pct)
    # --- one open position per ticker, counts ---
    held = p.ticker in book.positions or p.ticker in book.open_buy_notional
    check("one_position_per_ticker", not held, held, False)
    n_open = len(set(book.positions) | set(book.open_buy_notional))
    check("max_open_positions", n_open < pol.max_open_positions, n_open, pol.max_open_positions)
    check("max_new_buys_per_day", book.buys_today < pol.max_new_buys_per_day, book.buys_today,
          pol.max_new_buys_per_day)
    # --- quote quality ---
    pa = price_anchor(q.bid, q.ask, q.time, q.last, q.last_time, g.now, max_spread_bps=pol.max_spread_bps,
                      max_quote_age_s=pol.max_quote_age_s, max_trade_age_s=pol.max_trade_age_s,
                      allow_last_trade=pol.price_from_last_trade_when_wide)
    check("quote_present", pa.present, {"bid": q.bid, "ask": q.ask, "last": q.last}, "bid>0, ask>=bid")
    check("quote_fresh", pa.fresh, pa.age_s, pa.max_age_s)
    check("max_spread", pa.spread_ok,
          pa.spread_bps if pa.source != "iex_last_trade" else {"iex_spread_bps": pa.spread_bps,
                                                                 "priced_from": "last_trade"},
          pol.max_spread_bps)
    anchor = pa.price
    chase = (anchor / p.reference_price - 1) * 100 if anchor and p.reference_price > 0 else None
    check("max_chase_vs_decision", chase is not None and chase <= pol.max_chase_pct,
          None if chase is None else round(chase, 3), pol.max_chase_pct)

    if anchor is None or eq <= 0:
        return RiskResult("rejected", 0, None, None, None, reasons, checks)

    limit = round_price(anchor * (1 + pol.limit_offset_bps / 10_000), mode="up")
    stop = round_price(float(limit) * (1 - p.stop_loss_pct / 100), mode="down")
    tp = round_price(float(limit) * (1 + p.take_profit_pct / 100), mode="up")
    px = float(limit)
    # --- sizing: smallest budget wins ---
    committed = sum(book.open_buy_notional.values())
    sector = _sector_key(p.ticker, book, p.sector)
    sector_used = sum(v for s, v in book.positions.items() if _sector_key(s, book, None) == sector) + sum(
        v for s, v in book.open_buy_notional.items() if _sector_key(s, book, None) == sector)
    budgets = {
        "target_position": eq * pol.target_position_pct / 100,
        "hard_cap": eq * pol.hard_cap_pct / 100,
        "risk_per_trade": eq * pol.risk_per_trade_pct / 100 / (p.stop_loss_pct / 100) if p.stop_loss_pct > 0 else 0,
        "cash_floor": book.cash - committed - eq * pol.cash_floor_pct / 100,
        "sector_room": eq * pol.max_sector_pct / 100 - sector_used,
    }
    binding = min(budgets, key=budgets.get)
    qty = max(0, math.floor(budgets[binding] / px))
    target_qty = max(0, math.floor(budgets["target_position"] / px))
    checks.append({"name": "sizing", "ok": qty >= 1, "value": {k: round(v, 2) for k, v in budgets.items()},
                   "limit": {"binding": binding, "price": px, "qty": qty, "target_qty": target_qty,
                             "sector": sector, "committed_buys": round(committed, 2)}})
    if qty < 1:
        reasons.append(f"size_below_one_share:{binding}")
    notional = qty * px
    # Belt and braces: the rule-4 and rule-5 invariants are re-checked on the final numbers.
    check("post_trade_position_le_cap", notional <= eq * pol.hard_cap_pct / 100 + 1e-6, round(notional, 2),
          round(eq * pol.hard_cap_pct / 100, 2))
    check("post_trade_cash_ge_floor", book.cash - committed - notional >= eq * pol.cash_floor_pct / 100 - 1e-6,
          round(book.cash - committed - notional, 2), round(eq * pol.cash_floor_pct / 100, 2))
    check("stop_below_entry", stop <= limit - Decimal("0.01"), str(stop), str(limit))

    if reasons:
        return RiskResult("rejected", 0, limit, stop, tp, reasons, checks, binding)
    verdict = "approved" if qty >= target_qty else "resized"
    return RiskResult(verdict, qty, limit, stop, tp, [] if verdict == "approved" else [f"resized_by:{binding}"],
                      checks, binding)
