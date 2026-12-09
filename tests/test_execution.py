"""M3 execution against the fake broker: entries, protection, exits, restarts, failures. No network."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from anchorline.db.models import Alert, Order
from anchorline.execution.broker import OrderSpec, deadline_session
from anchorline.execution.fake import weekday_sessions
from anchorline.risk.policy import propose_change
from exechelp import World


def orders(w, **where):
    with w.sf() as s:
        q = select(Order)
        for k, v in where.items():
            q = q.where(getattr(Order, k) == v)
        return list(s.scalars(q.order_by(Order.id)).all())


def alerts(w):
    with w.sf() as s:
        return list(s.scalars(select(Alert)).all())


def stop_leg(w, sym="ACME"):
    return [o for o in w.broker.orders.values() if o.symbol == sym and o.type == "stop" and o.is_open]


def open_acme(w, **kw):
    did = w.propose(**kw)
    w.cycle()  # submits the bracket; fake fills at once (price <= limit)
    w.cycle()  # adopts the fill
    t = w.trades()[0]
    assert t.status == "open", t.status
    return did, t


# ------------------------------------------------------------------ entry
def test_entry_is_a_whole_share_bracket_with_deterministic_id_and_broker_side_stop():
    w = World()
    did, t = open_acme(w)
    spec = w.broker.submits[0]
    assert spec.client_order_id == f"al-d{did}-entry" and spec.order_class == "bracket"
    assert spec.qty == 79 and spec.type == "limit" and spec.time_in_force == "gtc"
    assert spec.stop_loss_stop == Decimal("96.22") and spec.take_profit_limit == Decimal("108.25")
    assert len(stop_leg(w)) == 1 and stop_leg(w)[0].qty == 79  # the stop lives at the broker
    assert t.entry_qty == 79 and t.entry_session_date == date(2026, 12, 15)
    assert t.exit_deadline_session == date(2026, 12, 17)  # Tue = day 1 -> Thu = day 3
    assert t.headline and t.news_url and t.news_published_at and t.thesis and t.source_name
    d = w.decision(did)
    assert d.status == "approved" and d.risk["verdict"] == "approved" and d.risk["policy_version_id"]


def test_deadline_uses_the_calendar_not_weekdays():
    sessions = weekday_sessions(date(2026, 12, 21), date(2027, 1, 8), holidays={date(2026, 12, 25)})
    assert deadline_session(sessions, date(2026, 12, 23), 3) == date(2026, 12, 28)  # skips Fri 25 Dec


def test_dry_run_records_but_never_submits():
    w = World(dry_run=True)
    did = w.propose()
    rep = w.cycle()
    assert w.broker.submits == [] and rep.counts["dry_run_entries"] == 1
    assert w.trades()[0].status == "dry_run" and orders(w)[0].status == "dry_run"


def test_kill_switch_blocks_entries_but_exits_still_run():
    w = World()
    _, t = open_acme(w)
    w.cfg.kill_switch = True
    w.propose("BETA", ref=50.0)
    w.clock.set_et(date(2026, 12, 17), 15, 1)
    w.cycle(3)
    assert w.trades()[0].status == "closed" and w.trades()[0].exit_reason == "time"
    assert [s.symbol for s in w.broker.submits if s.side == "buy"] == ["ACME"]


def test_window_closed_defers_then_stale_proposal_is_rejected():
    w = World()
    w.clock.set_et(date(2026, 12, 15), 15, 45)  # closing buffer
    did = w.propose(age_min=0)
    rep = w.cycle()
    assert rep.counts["deferred:closing_buffer"] == 1 and w.decision(did).status == "proposed"
    w.clock.advance(minutes=40)
    w.cycle()
    assert w.decision(did).status == "rejected"


def test_two_proposals_together_never_breach_the_cash_floor():
    w = World()
    w.broker.cash = Decimal(18_000)  # equity 100k = 18k cash + 82k other holdings
    w.broker.qty["HOLD"], w.broker.prices["HOLD"] = Decimal(820), Decimal(100)
    with w.sf() as s:
        propose_change(s, {"close_unexplained_positions": False}, origin="operator", now=w.clock())
    a = w.propose("ACME", score=0.7)
    b = w.propose("BETA", score=0.66, ref=50.0)
    w.cycle()
    assert w.decision(a).status == "approved"
    rb = w.decision(b).risk
    assert w.decision(b).status in ("resized", "rejected") and rb["binding"] == "cash_floor"
    assert rb["qty"] * float(rb["limit_price"] or 0) <= 18_000 - 79 * 100.23 - 10_000
    assert float(w.broker.cash) >= 0.10 * 100_000 - 1


def test_max_new_buys_per_day_counts_trades_opened_in_the_same_cycle():
    w = World()
    with w.sf() as s:
        propose_change(s, {"max_new_buys_per_day": 1}, origin="operator", now=w.clock())
    a, b = w.propose("ACME"), w.propose("BETA", ref=50.0)
    w.cycle()
    assert w.decision(a).status == "approved" and "max_new_buys_per_day" in w.decision(b).risk["reasons"]


def test_one_position_per_ticker():
    w = World()
    open_acme(w)
    again = w.propose("ACME", score=0.9, age_min=1)
    w.cycle()
    assert "one_position_per_ticker" in w.decision(again).risk["reasons"]


# ------------------------------------------------------------------ restart / duplicates
def test_timeout_after_accept_is_adopted_and_restart_never_double_buys():
    w = World()
    w.broker.timeout_after_accept = 1
    w.propose()
    w.cycle()
    w.cycle()
    w.cycle()  # a "restarted" executor each time (new object, same DB)
    assert len([s for s in w.broker.submits if s.side == "buy"]) == 1
    assert w.trades()[0].status == "open" and orders(w, purpose="entry")[0].broker_order_id


def test_lost_submit_is_failed_after_grace_without_resending():
    w = World()
    w.broker.timeout_before_accept = 1
    w.propose()
    w.cycle()
    assert orders(w, purpose="entry")[0].status == "pending_submit"
    w.clock.advance(seconds=120)
    w.cycle()
    assert orders(w, purpose="entry")[0].status == "submit_failed" and w.trades()[0].status == "cancelled"
    assert w.broker.submits == []


def test_crash_between_accept_and_record_is_adopted_on_restart():
    w = World()
    w.broker.timeout_after_accept = 1  # broker accepted...
    w.broker.fail_calls["get_by_client_id"] = 1  # ...and the immediate lookup also failed (outage)
    w.propose()
    w.cycle()
    assert orders(w, purpose="entry")[0].status == "pending_submit"
    w.cycle(2)  # "restart": the deterministic id is found at the broker and adopted
    assert len([x for x in w.broker.submits if x.side == "buy"]) == 1
    assert w.trades()[0].status == "open"


def test_duplicate_client_order_id_is_adopted_not_resent():
    from anchorline.db.models import Order as O

    w = World()
    did = w.propose()
    spec = OrderSpec(f"al-d{did}-entry", "ACME", "buy", 5, "limit", "gtc", order_class="bracket",
                     limit_price=Decimal("101"), take_profit_limit=Decimal("110"), stop_loss_stop=Decimal("95"))
    first = w.broker.submit(spec)
    ex = w.executor()
    with w.sf() as s:
        row = ex._record(s, spec, purpose="entry", decision_id=did)
        bo = ex._submit(s, row, spec)  # same id again -> DuplicateClientOrderId -> adopt
        assert bo.id == first.id and s.get(O, row.id).broker_order_id == first.id
    assert len(w.broker.orders) == len({o.id for o in w.broker.orders.values()})
    assert sum(1 for o in w.broker.orders.values() if o.side == "buy") == 1


def test_unexplained_close_cancels_live_legs_first():
    w = World()
    w.broker.submit(OrderSpec("manual-1", "ACME", "buy", 5, "limit", "gtc", order_class="bracket",
                              limit_price=Decimal("101"), take_profit_limit=Decimal("110"), stop_loss_stop=Decimal("95")))
    w.cycle(3)
    assert "ACME" not in w.broker.qty and not orders(w, status="rejected")


def test_lease_blocks_a_second_worker():
    w = World()
    w.propose()
    a = w.executor("worker-a")
    assert a.acquire()
    rep = w.executor("worker-b").cycle()
    assert rep.counts["lease_held_elsewhere"] == 1 and w.broker.submits == []
    a.release()
    assert w.executor("worker-b").cycle().counts["lease_held_elsewhere"] == 0


# ------------------------------------------------------------------ fills
def test_partial_fill_then_cancel_protects_the_filled_shares():
    w = World()
    w.broker.partial["ACME"] = 0.5
    w.propose()
    w.cycle()
    w.broker.prices["ACME"] = Decimal(105)  # above the limit: the rest will not fill
    w.clock.advance(minutes=6)
    w.cycle(3)
    t = w.trades()[0]
    assert t.status == "open" and t.entry_qty == 39
    assert sum(o.qty for o in stop_leg(w)) == 39  # OCO protection for exactly the filled shares


def test_unfilled_entry_is_cancelled():
    w = World()
    w.broker.prices["ACME"] = Decimal(100)
    w.propose()
    w.broker.halted.add("ACME")
    w.cycle()
    w.clock.advance(minutes=6)
    w.cycle(2)
    assert w.trades()[0].status == "cancelled" and w.broker.qty == {}


def test_broker_reject_cancels_trade_and_is_recorded():
    w = World()
    w.broker.reject["ACME"] = "asset ACME is not tradable"
    w.propose()
    w.cycle()
    assert w.trades()[0].status == "cancelled" and orders(w)[0].status == "rejected"
    assert "not tradable" in orders(w)[0].error


# ------------------------------------------------------------------ exits
def test_stop_loss_fills_at_the_broker_and_trade_closes():
    w = World()
    open_acme(w)
    w.broker.prices["ACME"] = Decimal("95.00")
    w.cycle()
    t = w.trades()[0]
    assert t.status == "closed" and t.exit_reason == "stop" and t.realized_pnl < 0
    assert w.broker.qty == {}


def test_take_profit_closes():
    w = World()
    open_acme(w)
    w.broker.prices["ACME"] = Decimal("109.00")
    w.cycle()
    assert w.trades()[0].exit_reason == "target"


def test_time_exit_on_third_session_cancels_legs_then_sells():
    w = World()
    open_acme(w)
    w.clock.set_et(date(2026, 12, 16), 15, 30)
    w.cycle()
    assert w.trades()[0].status == "open"  # day 2: hold
    w.clock.set_et(date(2026, 12, 17), 15, 1)
    w.cycle(2)
    t = w.trades()[0]
    assert t.status == "closed" and t.exit_reason == "time" and w.broker.qty == {}
    assert w.broker.cancels, "protection must be cancelled before the sell"
    assert not orders(w, status="rejected"), "no 'insufficient qty' rejects"


def test_planned_one_day_hold_exits_same_session():
    w = World()
    open_acme(w, planned=1)
    assert w.trades()[0].planned_exit_date == date(2026, 12, 15)
    w.clock.set_et(date(2026, 12, 15), 15, 1)
    w.cycle(2)
    assert w.trades()[0].exit_reason == "planned" and w.broker.qty == {}


def test_final_day_flatten():
    w = World()
    w.clock.set_et(date(2026, 12, 17), 11, 0)
    open_acme(w)
    assert w.trades()[0].exit_deadline_session == date(2026, 12, 21)
    w.clock.set_et(date(2026, 12, 18), 15, 31)
    w.cycle(2)
    assert w.trades()[0].exit_reason == "final" and w.broker.qty == {}


def test_final_day_entry_cutoff():
    w = World()
    w.clock.set_et(date(2026, 12, 18), 12, 5)
    did = w.propose(age_min=0)
    rep = w.cycle()
    assert rep.counts["deferred:final_day_cutoff"] == 1 and w.broker.submits == []


def test_halted_exit_is_retried_with_alert():
    w = World()
    open_acme(w)
    w.clock.set_et(date(2026, 12, 17), 15, 1)
    w.broker.halted.add("ACME")
    w.cycle(2)
    w.clock.advance(minutes=4)
    w.cycle(2)
    assert any(a.kind == "exit_not_filling" for a in alerts(w))
    assert len(orders(w, purpose="exit")) >= 2  # re-submitted after cancelling the stuck one
    w.broker.halted.clear()
    w.cycle(2)
    assert w.trades()[0].status == "closed"


def test_drift_above_10pct_is_trimmed_and_reprotected():
    w = World()
    open_acme(w)
    # Drift without a price move: equity falls (losses elsewhere), so 79 x $100 becomes 10.5% of equity.
    w.broker.cash -= Decimal(25_000)
    w.cycle(4)
    eq = w.broker.account().equity
    pos = w.broker.positions()["ACME"]
    assert pos.market_value / eq * 100 <= 9.5
    assert w.trades()[0].status == "open"
    assert sum(o.qty for o in stop_leg(w)) == pos.qty  # protection matches the smaller position


# ------------------------------------------------------------------ reconcile / failures
def test_unexplained_position_is_alerted_and_closed():
    w = World(prices={"ACME": 100.0, "GHOST": 20.0})
    w.broker.qty["GHOST"] = Decimal(10)
    w.cycle(2)
    assert any(a.kind == "unexplained_position" and a.severity == "critical" for a in alerts(w))
    assert "GHOST" not in w.broker.qty


def test_unexplained_position_alert_only_when_policy_says_so():
    w = World(prices={"ACME": 100.0, "GHOST": 20.0})
    with w.sf() as s:
        propose_change(s, {"close_unexplained_positions": False}, origin="operator", now=w.clock())
    w.broker.qty["GHOST"] = Decimal(10)
    w.cycle(2)
    assert any(a.kind == "unexplained_position" for a in alerts(w)) and w.broker.qty["GHOST"] == 10


def test_broker_outage_is_survived_and_next_cycle_recovers():
    w = World()
    w.propose()
    w.broker.fail_calls["account"] = 1
    rep = w.cycle()
    assert rep.counts["cycle_error"] == 1 and w.broker.submits == []
    w.cycle(2)
    assert w.trades()[0].status == "open"


def test_one_trade_failing_does_not_block_other_exits():
    w = World(prices={"ACME": 100.0, "BETA": 50.0})
    w.propose("ACME")
    w.propose("BETA", ref=50.0)
    w.cycle(2)
    w.clock.set_et(date(2026, 12, 17), 15, 1)
    w.broker.fail_calls["get_by_client_id"] = 1  # first trade's sync blows up once
    w.cycle(3)
    assert {t.exit_reason for t in w.trades()} == {"time"}


def test_daily_loss_breaker_stops_entries():
    w = World()
    w.broker.last_equity = 103_000.0
    did = w.propose()
    w.cycle()
    assert "daily_loss_breaker" in w.decision(did).risk["reasons"]


def test_replay_proposals_are_never_traded():
    w = World()
    w.propose(mode="replay")
    w.cycle()
    assert w.broker.submits == [] and w.trades() == []


def test_execution_never_targets_a_live_endpoint():
    from pathlib import Path

    pkg = Path(__file__).resolve().parents[1] / "src" / "anchorline" / "execution"
    for f in pkg.glob("*.py"):
        text = f.read_text(encoding="utf-8")
        assert "https://api.alpaca.markets" not in text and "paper=False" not in text
