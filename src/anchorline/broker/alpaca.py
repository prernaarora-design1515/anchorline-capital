"""Alpaca access for M0: read-only.

Order placement is deliberately absent until M3 (risk engine + execution). `BrokerReader`
exposes no method that can create, replace or cancel an order.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import requests

from anchorline.config import PAPER_BASE_URL, WorkerSettings, assert_paper
from anchorline.net import call_with_retry


class _TimeoutSession(requests.Session):
    """alpaca-py's REST client calls Session.request without a timeout; add one."""

    def __init__(self, timeout: float) -> None:
        super().__init__()
        self._timeout = timeout

    def request(self, *args: Any, **kwargs: Any):  # type: ignore[override]
        kwargs.setdefault("timeout", self._timeout)
        return super().request(*args, **kwargs)


def build_trading_client(settings: WorkerSettings):
    """Build a TradingClient that can only reach the paper API (rule 1)."""
    from alpaca.trading.client import TradingClient

    assert_paper(settings.alpaca_base_url, paper_flag=True)
    client = TradingClient(
        api_key=settings.alpaca_api_key_id.get_secret_value(),
        secret_key=settings.alpaca_api_secret_key.get_secret_value(),
        paper=True,
        url_override=PAPER_BASE_URL,  # explicit; never taken from env
    )
    client._session = _TimeoutSession(settings.http_timeout_seconds)  # noqa: SLF001
    return client


class BrokerReader:
    """Read-only broker calls, each with timeout + bounded retry + logged outcome."""

    def __init__(self, client: Any, attempts: int = 3) -> None:
        self._c = client
        self._attempts = attempts

    def account(self):
        return call_with_retry("alpaca.get_account", self._c.get_account, attempts=self._attempts)

    def clock(self):
        return call_with_retry("alpaca.get_clock", self._c.get_clock, attempts=self._attempts)

    def calendar(self, start: date, end: date):
        from alpaca.trading.requests import GetCalendarRequest

        req = GetCalendarRequest(start=start, end=end)
        return call_with_retry(
            "alpaca.get_calendar", lambda: self._c.get_calendar(req), attempts=self._attempts
        )

    def account_configuration(self):
        return call_with_retry(
            "alpaca.get_account_configurations",
            self._c.get_account_configurations,
            attempts=self._attempts,
        )

    def positions(self):
        return call_with_retry("alpaca.get_all_positions", self._c.get_all_positions, attempts=self._attempts)

    def open_buy_symbols(self) -> set[str]:
        """Symbols with a working BUY order (read-only; used so M2 never proposes a second entry)."""
        from alpaca.trading.enums import QueryOrderStatus
        from alpaca.trading.requests import GetOrdersRequest

        req = GetOrdersRequest(status=QueryOrderStatus.OPEN, limit=500)
        rows = call_with_retry("alpaca.get_orders", lambda: self._c.get_orders(filter=req), attempts=self._attempts)
        return {o.symbol for o in rows if str(getattr(o.side, "value", o.side)).lower() == "buy"}
