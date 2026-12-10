"""M9 failure drills that were not already covered elsewhere (see docs/M9_REVIEW.md for the full map)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy.exc import OperationalError

from anchorline.execution.executor import Executor
from exechelp import World
from test_execution import open_acme, stop_leg


def _broken_sf():
    def sf():
        raise OperationalError("SELECT 1", {}, Exception("could not connect to server"))
    return sf


def test_database_down_positions_stay_protected_by_the_broker_stop_and_recover():
    w = World()
    open_acme(w)
    assert stop_leg(w), "a broker-side stop must exist before any outage"
    dead = Executor(_broken_sf(), w.broker, w.cfg, quote=w.quote, now=w.clock, holder="test-worker")
    w.broker.prices["ACME"] = Decimal("90.00")  # falls through the stop while the database is down
    for _ in range(3):
        w.broker.tick()
        with pytest.raises(OperationalError):
            dead.cycle()  # the scheduler records the error; the watchdog restarts the worker if it persists
    assert "ACME" not in w.broker.qty  # the broker's own stop sold it with no help from us
    w.cycle()  # database back: the fill is adopted and the trade closed with the real price
    t = w.trades()[0]
    assert t.status == "closed" and t.exit_reason == "stop" and t.exit_avg_price == Decimal("90.00")


def test_thirty_percent_gap_down_is_sold_at_the_gap_price_not_the_stop():
    w = World()
    open_acme(w)
    w.broker.prices["ACME"] = Decimal("70.00")
    w.cycle()
    t = w.trades()[0]
    assert t.status == "closed" and t.exit_reason == "stop"
    assert t.exit_avg_price == Decimal("70.00") and t.realized_pnl < 0  # stop becomes a market sell
    assert w.broker.qty == {}


def test_halted_stock_down_30_percent_is_sold_when_trading_resumes():
    w = World()
    open_acme(w)
    w.broker.halted.add("ACME")
    w.broker.prices["ACME"] = Decimal("70.00")
    w.cycle(3)
    assert w.trades()[0].status == "open" and "ACME" in w.broker.qty  # nothing can fill during a halt
    w.broker.halted.discard("ACME")
    w.cycle(2)
    t = w.trades()[0]
    assert t.status == "closed" and w.broker.qty == {}


def test_kill_switch_mid_week_still_lets_every_exit_run():
    w = World()
    open_acme(w)
    w.cfg.kill_switch = True
    w.clock.set_et(date(2026, 12, 17), 15, 31)  # third session: time exit due
    w.cycle(3)
    assert w.trades()[0].status == "closed" and w.broker.qty == {}


def test_windows_autostart_task_does_not_use_the_blocked_exe_launcher():
    from pathlib import Path

    ps1 = (Path(__file__).parents[1] / "scripts" / "windows" / "install-worker-task.ps1").read_text(encoding="utf-8")
    assert r'.venv\Scripts\python.exe"' in ps1 and "-m anchorline.cli supervise" in ps1
    assert not any("anchorline.exe\"" in ln for ln in ps1.splitlines() if not ln.lstrip().startswith("#"))
