"""M3 adapters: Alpaca request mapping (no network), SEC sector mapping, live quote parsing, demo CLI."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

from anchorline.execution.broker import AlpacaBroker, OrderSpec, from_alpaca, to_alpaca_request
from anchorline.risk.sectors import fetch_sector, sic_sector


def test_bracket_maps_to_alpaca_limit_bracket_without_extended_hours():
    from alpaca.trading.enums import OrderClass, TimeInForce

    r = to_alpaca_request(OrderSpec("al-d1-entry", "ACME", "buy", 79, "limit", "gtc", order_class="bracket",
                                    limit_price=Decimal("100.23"), take_profit_limit=Decimal("108.25"),
                                    stop_loss_stop=Decimal("96.22")))
    assert r.order_class == OrderClass.BRACKET and r.time_in_force == TimeInForce.GTC
    assert r.limit_price == 100.23 and r.take_profit.limit_price == 108.25 and r.stop_loss.stop_price == 96.22
    assert r.qty == 79 and r.client_order_id == "al-d1-entry" and r.extended_hours is False


def test_oco_and_market_exit_mapping():
    from alpaca.trading.enums import OrderClass, OrderSide

    oco = to_alpaca_request(OrderSpec("al-t1-protect-1", "ACME", "sell", 39, "limit", "gtc", order_class="oco",
                                      take_profit_limit=Decimal("108.25"), stop_loss_stop=Decimal("96.22")))
    assert oco.order_class == OrderClass.OCO and oco.side == OrderSide.SELL and oco.limit_price == 108.25
    mkt = to_alpaca_request(OrderSpec("al-t1-exit-1", "ACME", "sell", 39, "market", "day"))
    assert mkt.side == OrderSide.SELL and mkt.time_in_force.value == "day"


@pytest.mark.parametrize("kw", [dict(qty=0), dict(qty=1.5), dict(side="sell", order_class="bracket"),
                                dict(client_order_id="x" * 129), dict(type="stop")])
def test_order_spec_invariants(kw):
    base = dict(client_order_id="c", symbol="ACME", side="buy", qty=1, type="limit", time_in_force="day",
                order_class="bracket", limit_price=Decimal("1"), take_profit_limit=Decimal("2"),
                stop_loss_stop=Decimal("0.5"))
    base.update(kw)
    with pytest.raises(ValueError):
        OrderSpec(**base)


def test_from_alpaca_reads_nested_legs():
    leg = SimpleNamespace(id="l1", client_order_id="c#sl", symbol="ACME", side="sell", qty="5", filled_qty="0",
                          filled_avg_price=None, status=SimpleNamespace(value="held"), type="stop", order_type="stop",
                          order_class="bracket", limit_price=None, stop_price="95", submitted_at=None, filled_at=None,
                          legs=None)
    o = SimpleNamespace(id="p1", client_order_id="c", symbol="ACME", side=SimpleNamespace(value="buy"), qty="5",
                        filled_qty="5", filled_avg_price="100.1", status="filled", type="limit", order_type="limit",
                        order_class=SimpleNamespace(value="bracket"), limit_price="101", stop_price=None,
                        submitted_at=None, filled_at=None, legs=[leg])
    b = from_alpaca(o)
    assert b.status == "filled" and b.filled_qty == 5 and b.legs[0].stop_price == Decimal("95") and b.legs[0].is_open


def test_alpaca_broker_shorting_flag_and_positions():
    c = SimpleNamespace(get_account_configurations=lambda: SimpleNamespace(no_shorting=True),
                        get_all_positions=lambda: [SimpleNamespace(symbol="ACME", qty="10", market_value="1000",
                                                                   avg_entry_price="99", current_price="100")])
    b = AlpacaBroker(c, attempts=1)
    assert b.shorting_enabled() is False and b.positions()["ACME"].qty == 10


@pytest.mark.parametrize("sic,sector", [(2834, "Pharma & Biotech"), (7372, "Software & IT Services"),
                                        (6021, "Banks"), (3711, "Manufacturing"), (5812, "Retail Trade"),
                                        (None, None), ("x", None), (9999, None)])
def test_sic_sector(sic, sector):
    assert sic_sector(sic) == sector


def test_fetch_sector_uses_sec_and_fails_soft():
    from anchorline.news.http import Fetcher

    def h(req):
        assert req.url.path == "/submissions/CIK0000320193.json"
        return httpx.Response(200, json={"sic": "3571"})

    f = Fetcher(user_agent="t", client=httpx.Client(transport=httpx.MockTransport(h)), attempts=1, sleep=lambda s: None)
    assert fetch_sector(f, "320193") == "Computer Hardware"
    bad = Fetcher(user_agent="t", client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500))),
                  attempts=1, sleep=lambda s: None)
    assert fetch_sector(bad, "1") is None and fetch_sector(f, None) is None


def test_live_quote_parses_iex_latest():
    from anchorline.news.http import Fetcher
    from anchorline.signals.market import AlpacaMarketData

    def h(req):
        assert req.url.params["feed"] == "iex"
        return httpx.Response(200, json={"quote": {"bp": 99.9, "ap": 100.1, "t": "2026-12-15T15:59:59Z"}})

    s = SimpleNamespace(alpaca_api_key_id=SimpleNamespace(get_secret_value=lambda: "k"),
                        alpaca_api_secret_key=SimpleNamespace(get_secret_value=lambda: "s"))
    m = AlpacaMarketData(s, Fetcher(user_agent="t", client=httpx.Client(transport=httpx.MockTransport(h)), attempts=1,
                                    sleep=lambda x: None))
    q = m.quote("ACME")
    assert (q.bid, q.ask) == (99.9, 100.1) and q.time == datetime(2026, 12, 15, 15, 59, 59, tzinfo=timezone.utc)


def test_execute_demo_cli_runs_offline():
    from typer.testing import CliRunner

    from anchorline.cli import cli

    r = CliRunner().invoke(cli, ["execute", "--demo"])
    assert r.exit_code == 0, r.output
    assert "bracket buy" in r.output and "closed (time)" in r.output and "Real orders placed: 0" in r.output
