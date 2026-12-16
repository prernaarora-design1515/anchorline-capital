"""M3 risk engine (pure) and versioned policy bounds."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from anchorline.risk import engine
from anchorline.risk.engine import Book, Gates, Proposal, Quote, evaluate, round_price
from anchorline.risk.policy import DEFAULT, Policy, current, propose_change
from newshelp import make_db

NOW = datetime(2026, 12, 15, 16, 0, tzinfo=timezone.utc)


def prop(**kw) -> Proposal:
    base = dict(decision_id=1, ticker="ACME", score=0.66, reference_price=100.0, stop_loss_pct=4.0,
                take_profit_pct=8.0, created_at=NOW - timedelta(minutes=2), has_linkable_news=True, eligible=True,
                last_close=100.0, adv20_usd=200e6, sector="Manufacturing")
    base.update(kw)
    return Proposal(**base)


def quote(ask=100.02, bid=99.98, age_s=1) -> Quote:
    return Quote(bid=bid, ask=ask, time=NOW - timedelta(seconds=age_s))


def book(**kw) -> Book:
    base = dict(equity=100_000.0, cash=100_000.0, last_equity=100_000.0, peak_equity=100_000.0)
    base.update(kw)
    return Book(**base)


GATES = Gates(now=NOW, kill_switch=False, window_reason=None)


def run(p=None, q=None, b=None, g=GATES, pol=DEFAULT):
    return evaluate(p or prop(), q or quote(), b or book(), g, pol)


# ------------------------------------------------------------------ sizing
def test_approved_at_target_size_with_marketable_limit_and_bracket_prices():
    r = run()
    assert r.verdict == "approved" and r.binding == "target_position"
    assert r.limit_price == Decimal("100.23")  # ask 100.02 + 20 bps, rounded UP to the cent
    assert r.qty == 79 and r.qty * float(r.limit_price) <= 8_000
    assert r.stop_price == Decimal("96.22") and r.take_profit_price == Decimal("108.25")
    assert r.stop_price <= r.limit_price - Decimal("0.01")


def test_risk_per_trade_resizes_wide_stops():
    r = run(prop(stop_loss_pct=10.0, take_profit_pct=15.0))
    assert r.verdict == "resized" and r.binding == "risk_per_trade"
    assert r.qty == int(750 / 0.10 / 100.23)  # 0.75% of equity at risk over a 10% stop = $7,500


def test_cash_floor_counts_cash_not_buying_power_and_open_buys():
    r = run(b=book(cash=15_000))
    assert r.verdict == "resized" and r.binding == "cash_floor" and r.qty * 100.23 <= 5_000
    r2 = run(b=book(cash=18_000, open_buy_notional={"BETA": 7_950}))
    assert r2.verdict == "rejected" and "size_below_one_share:cash_floor" in r2.reasons


def test_sector_cap_resizes_then_rejects():
    r = run(b=book(positions={"X1": 8_000, "X2": 8_000, "X3": 4_000}, sectors={"X1": "Manufacturing",
                                                                                 "X2": "Manufacturing", "X3": "Manufacturing"}))
    assert r.verdict == "resized" and r.binding == "sector_room" and r.qty * 100.23 <= 5_000
    r2 = run(b=book(positions={"X1": 8_000, "X2": 8_000, "X3": 8_000, "X4": 1_000},
                    sectors={k: "Manufacturing" for k in ("X1", "X2", "X3", "X4")}))
    assert r2.verdict == "rejected"


def test_unknown_sector_shares_one_bucket():
    # 24k already sits in "unknown"; the 25% cap leaves $1,000 of room = 9 shares at $100.23.
    r = run(p=prop(sector=None), b=book(positions={"U1": 8_000, "U2": 8_000, "U3": 8_000}))
    assert r.verdict == "resized" and r.binding == "sector_room" and r.qty == 9


@pytest.mark.parametrize("over,reason", [
    (dict(positions={"ACME": 8000}), "one_position_per_ticker"),
    (dict(open_buy_notional={"ACME": 8000}), "one_position_per_ticker"),
    (dict(positions={f"S{i}": 1000 for i in range(8)}), "max_open_positions"),
    (dict(buys_today=6), "max_new_buys_per_day"),
    (dict(equity=97_900, last_equity=100_000), "daily_loss_breaker"),
    (dict(equity=93_900, last_equity=94_000, peak_equity=100_000), "drawdown_breaker"),
    (dict(account_blocked=True), "account_not_blocked"),
    (dict(shorting_enabled=True), "shorting_disabled"),
])
def test_book_limits_reject(over, reason):
    b = book(**over)
    if "equity" in over:
        b.cash = over["equity"]
    r = run(b=b)
    assert r.verdict == "rejected" and reason in r.reasons


@pytest.mark.parametrize("p,q,reason", [
    (dict(mode="replay"), {}, "mode_live"),
    (dict(has_linkable_news=False), {}, "linkable_news_reason"),
    (dict(eligible=None), {}, "ticker_eligible"),
    (dict(score=0.5), {}, "score_threshold"),
    (dict(created_at=NOW - timedelta(minutes=45)), {}, "proposal_fresh"),
    (dict(last_close=4.0), {}, "min_price"),
    (dict(adv20_usd=5e6), {}, "min_liquidity_adv20"),
    (dict(stop_loss_pct=12), {}, "stop_loss_in_range"),
    (dict(take_profit_pct=3), {}, "take_profit_above_stop"),
    ({}, dict(age_s=120), "quote_fresh"),
    ({}, dict(bid=99.0, ask=101.0), "max_spread"),
    ({}, dict(bid=101.95, ask=102.0), "max_chase_vs_decision"),
])
def test_proposal_and_quote_checks_reject(p, q, reason):
    r = run(prop(**p), quote(**q))
    assert r.verdict == "rejected" and reason in r.reasons


def test_missing_quote_rejects_without_prices():
    r = run(q=Quote(None, None, None))
    assert r.verdict == "rejected" and r.qty == 0 and r.limit_price is None


@pytest.mark.parametrize("g,reason", [
    (Gates(now=NOW, kill_switch=True, window_reason=None), "kill_switch_off"),
    (Gates(now=NOW, kill_switch=False, window_reason="closing_buffer"), "entry_window_open"),
])
def test_gates_reject(g, reason):
    assert reason in run(g=g).reasons


def test_entries_disabled_by_policy():
    assert "entries_enabled" in run(pol=Policy(entries_enabled=False)).reasons


def test_every_check_is_recorded_even_when_one_fails():
    r = run(prop(score=0.1), b=book(buys_today=99))
    names = {c["name"] for c in r.checks}
    assert {"score_threshold", "max_new_buys_per_day", "max_spread", "sizing", "post_trade_cash_ge_floor"} <= names
    assert {"score_threshold", "max_new_buys_per_day"} <= set(r.reasons)


def test_price_rounding_rules():
    assert round_price(100.234, mode="up") == Decimal("100.24")
    assert round_price(0.123456) == Decimal("0.1235")
    assert round_price(5.005, mode="down") == Decimal("5.00")


def test_position_never_exceeds_cap_even_for_tiny_prices():
    r = run(prop(last_close=6.0, reference_price=6.0), quote(bid=5.99, ask=6.0))
    assert r.verdict == "approved" and r.qty * float(r.limit_price) <= 8_000


# ------------------------------------------------------------------ policy table
def test_policy_seeds_and_versions_with_diff():
    sf = make_db()
    with sf() as s:
        pol, pid = current(s, now=NOW)
        assert pol == DEFAULT and pid
        row = propose_change(s, {"max_new_buys_per_day": 4}, origin="email", note="slower", now=NOW)
        assert row.version == 2 and row.diff == {"max_new_buys_per_day": [6, 4]}
        assert current(s, now=NOW + timedelta(seconds=1))[0].max_new_buys_per_day == 4


@pytest.mark.parametrize("bad", [{"target_position_pct": 12}, {"hard_cap_pct": 15}, {"cash_floor_pct": 5},
                                 {"max_holding_sessions": 5}, {"trim_trigger_pct": 9.9}, {"risk_per_trade_pct": 5},
                                 {"unknown_field": 1}, {"final_day_flatten_et": "15:55"}])
def test_policy_change_cannot_break_pilot_rules(bad):
    sf = make_db()
    with sf() as s:
        with pytest.raises(ValidationError):
            propose_change(s, bad, origin="email", now=NOW)
        assert current(s, now=NOW)[0] == DEFAULT


def test_engine_module_has_no_io():
    import inspect

    src = inspect.getsource(engine)
    for banned in ("import httpx", "requests", "sqlalchemy", "alpaca", "genai", "open("):
        assert banned not in src


# ------------------------------------------------------------------ free-plan IEX quotes
def _wide(last=100.0, trade_age=5, quote_age=5, bid=95.0, ask=105.0):
    return Quote(bid=bid, ask=ask, time=NOW - timedelta(seconds=quote_age), last=last,
                 last_time=NOW - timedelta(seconds=trade_age))


def test_wide_iex_spread_prices_the_limit_from_the_last_trade():
    r = run(q=_wide())
    assert r.verdict == "approved"
    assert r.limit_price == Decimal("100.20")  # last 100.00 + 20 bps: never above the last real trade + offset
    spread = next(c for c in r.checks if c["name"] == "max_spread")
    assert spread["ok"] and spread["value"]["priced_from"] == "last_trade"
    assert r.qty * float(r.limit_price) <= 8_000  # size rules unchanged


@pytest.mark.parametrize("q,reason", [
    (_wide(trade_age=600), "max_spread"),  # stale trade: no fallback
    (_wide(last=106.0), "max_spread"),  # trade outside the IEX quote: no fallback
    (_wide(last=None), "max_spread"),
    (_wide(quote_age=600), "quote_fresh"),
])
def test_wide_iex_spread_without_a_usable_last_trade_is_rejected(q, reason):
    r = run(q=q)
    assert r.verdict == "rejected" and reason in r.reasons and r.qty == 0


def test_fallback_can_be_switched_off_and_tight_quotes_still_use_the_ask():
    from anchorline.risk.policy import Policy

    off = Policy(price_from_last_trade_when_wide=False)
    assert "max_spread" in run(q=_wide(), pol=off).reasons
    tight = Quote(bid=99.98, ask=100.02, time=NOW, last=99.0, last_time=NOW)
    assert run(q=tight).limit_price == Decimal("100.23")  # ask-based, last trade ignored
