"""Broker interface used by the executor, plus the Alpaca PAPER adapter.

The executor only ever talks to `Broker`. Tests and the offline demo use `FakeBroker`
(execution/fake.py). `AlpacaBroker` is built only through `build_trading_client`, which refuses any
URL other than https://paper-api.alpaca.markets (rule 1).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from anchorline.net import call_with_retry

ET = ZoneInfo("America/New_York")
FINAL_STATUSES = {"filled", "canceled", "expired", "rejected", "replaced", "done_for_day", "stopped", "suspended"}
OPEN_STATUSES = {"new", "accepted", "pending_new", "partially_filled", "held", "accepted_for_bidding",
                 "pending_cancel", "pending_replace", "calculated", "pending_review"}


@dataclass
class OrderSpec:
    client_order_id: str
    symbol: str
    side: str  # buy | sell
    qty: int
    type: str  # limit | market
    time_in_force: str  # day | gtc
    order_class: str = "simple"  # simple | bracket | oco
    limit_price: Decimal | None = None
    take_profit_limit: Decimal | None = None
    stop_loss_stop: Decimal | None = None

    def __post_init__(self) -> None:
        # Hard invariants, independent of the risk engine: whole shares, long-only shapes, paper-safe.
        if not isinstance(self.qty, int) or self.qty < 1:
            raise ValueError("qty must be a whole number of shares >= 1")
        if len(self.client_order_id) > 128:
            raise ValueError("client_order_id longer than 128 characters")
        if self.side not in ("buy", "sell") or self.type not in ("limit", "market"):
            raise ValueError("unsupported side/type")
        if self.order_class == "bracket" and (self.side != "buy" or self.take_profit_limit is None
                                              or self.stop_loss_stop is None or self.time_in_force not in ("day", "gtc")):
            raise ValueError("bracket must be a buy with take-profit and stop-loss, tif day or gtc")
        if self.order_class == "oco" and (self.side != "sell" or self.take_profit_limit is None
                                          or self.stop_loss_stop is None):
            raise ValueError("oco must be a sell with take-profit and stop-loss")


@dataclass
class BrokerOrder:
    id: str
    client_order_id: str
    symbol: str
    side: str
    qty: Decimal
    filled_qty: Decimal
    filled_avg_price: Decimal | None
    status: str
    type: str
    order_class: str
    limit_price: Decimal | None = None
    stop_price: Decimal | None = None
    submitted_at: datetime | None = None
    filled_at: datetime | None = None
    legs: list["BrokerOrder"] = field(default_factory=list)

    @property
    def is_open(self) -> bool:
        return self.status not in FINAL_STATUSES


@dataclass
class PositionView:
    symbol: str
    qty: Decimal
    market_value: float
    avg_entry_price: float
    current_price: float


@dataclass
class AccountView:
    equity: float
    cash: float
    last_equity: float
    blocked: bool


@dataclass
class SessionDay:
    date: date
    open: datetime  # UTC-aware
    close: datetime


class BrokerError(RuntimeError):
    pass


class DuplicateClientOrderId(BrokerError):
    pass


class Broker(Protocol):
    def account(self) -> AccountView: ...
    def shorting_enabled(self) -> bool | None: ...
    def positions(self) -> dict[str, PositionView]: ...
    def open_orders(self) -> list[BrokerOrder]: ...
    def recent_orders(self, symbol: str, after: datetime) -> list[BrokerOrder]: ...
    def get_by_client_id(self, client_order_id: str) -> BrokerOrder | None: ...
    def submit(self, spec: OrderSpec) -> BrokerOrder: ...
    def cancel(self, order_id: str) -> None: ...
    def sessions(self, start: date, end: date) -> list[SessionDay]: ...


def _s(v: Any) -> str:
    return str(getattr(v, "value", v) or "").lower()


def _d(v: Any) -> Decimal | None:
    return None if v in (None, "") else Decimal(str(v))


def from_alpaca(o: Any) -> BrokerOrder:
    return BrokerOrder(
        id=str(o.id), client_order_id=o.client_order_id, symbol=o.symbol, side=_s(o.side),
        qty=_d(o.qty) or Decimal(0), filled_qty=_d(o.filled_qty) or Decimal(0), filled_avg_price=_d(o.filled_avg_price),
        status=_s(o.status), type=_s(o.type or o.order_type), order_class=_s(o.order_class) or "simple",
        limit_price=_d(o.limit_price), stop_price=_d(o.stop_price), submitted_at=o.submitted_at, filled_at=o.filled_at,
        legs=[from_alpaca(x) for x in (o.legs or [])])


def to_alpaca_request(spec: OrderSpec):
    from alpaca.trading.enums import OrderClass, OrderSide, TimeInForce
    from alpaca.trading.requests import LimitOrderRequest, MarketOrderRequest, StopLossRequest, TakeProfitRequest

    common = dict(symbol=spec.symbol, qty=spec.qty, side=OrderSide(spec.side),
                  time_in_force=TimeInForce(spec.time_in_force), client_order_id=spec.client_order_id,
                  extended_hours=False)
    if spec.order_class in ("bracket", "oco"):
        common["order_class"] = OrderClass(spec.order_class)
        common["take_profit"] = TakeProfitRequest(limit_price=float(spec.take_profit_limit))
        common["stop_loss"] = StopLossRequest(stop_price=float(spec.stop_loss_stop))
    if spec.type == "limit":
        lp = spec.limit_price if spec.order_class != "oco" else spec.take_profit_limit
        return LimitOrderRequest(limit_price=float(lp), **common)
    return MarketOrderRequest(**common)


class AlpacaBroker:
    """alpaca-py TradingClient (paper only) behind the Broker interface. Every call: timeout + retry + log.

    Submissions are NOT retried blindly: a timeout is followed by a lookup by client_order_id, because the
    broker may have accepted the order (Alpaca's FAQ: do not resend after a timeout).
    """

    def __init__(self, client: Any, attempts: int = 3) -> None:
        self._c, self._n = client, attempts

    def _call(self, name: str, fn, attempts: int | None = None):
        return call_with_retry(name, fn, attempts=attempts or self._n)

    def account(self) -> AccountView:
        a = self._call("alpaca.get_account", self._c.get_account)
        return AccountView(equity=float(a.equity), cash=float(a.cash), last_equity=float(a.last_equity or a.equity),
                           blocked=bool(a.trading_blocked or a.account_blocked))

    def shorting_enabled(self) -> bool | None:
        try:
            cfg = self._call("alpaca.get_account_configurations", self._c.get_account_configurations)
        except Exception:  # noqa: BLE001 - unknown is treated as "not proven enabled"; orders are long-only anyway
            return None
        return not bool(cfg.no_shorting)

    def positions(self) -> dict[str, PositionView]:
        out = {}
        for p in self._call("alpaca.get_all_positions", self._c.get_all_positions):
            out[p.symbol] = PositionView(p.symbol, Decimal(str(p.qty)), float(p.market_value or 0),
                                         float(p.avg_entry_price or 0), float(p.current_price or 0))
        return out

    def _orders(self, nested: bool = True, **kw) -> list[BrokerOrder]:
        from alpaca.trading.requests import GetOrdersRequest

        req = GetOrdersRequest(nested=nested, limit=500, **kw)
        return [from_alpaca(o) for o in self._call("alpaca.get_orders", lambda: self._c.get_orders(filter=req))]

    def open_orders(self) -> list[BrokerOrder]:
        """Every working order FLAT (legs listed on their own), so a filled bracket's live legs are visible."""
        from alpaca.trading.enums import QueryOrderStatus

        return self._orders(nested=False, status=QueryOrderStatus.OPEN)

    def recent_orders(self, symbol: str, after: datetime) -> list[BrokerOrder]:
        from alpaca.trading.enums import QueryOrderStatus

        return self._orders(status=QueryOrderStatus.ALL, symbols=[symbol], after=after)

    def get_by_client_id(self, client_order_id: str) -> BrokerOrder | None:
        from alpaca.common.exceptions import APIError

        try:
            return from_alpaca(self._call("alpaca.get_order_by_client_id",
                                          lambda: self._c.get_order_by_client_id(client_order_id)))
        except APIError as e:
            if getattr(e, "status_code", None) == 404 or "not found" in str(e).lower():
                return None
            raise

    def submit(self, spec: OrderSpec) -> BrokerOrder:
        from alpaca.common.exceptions import APIError

        req = to_alpaca_request(spec)
        try:
            return from_alpaca(self._call("alpaca.submit_order", lambda: self._c.submit_order(req), attempts=1))
        except APIError as e:
            if "client_order_id" in str(e).lower() and ("unique" in str(e).lower() or "exist" in str(e).lower()):
                raise DuplicateClientOrderId(str(e)) from e
            raise BrokerError(str(e)[:500]) from e

    def cancel(self, order_id: str) -> None:
        self._call("alpaca.cancel_order", lambda: self._c.cancel_order_by_id(order_id))

    def sessions(self, start: date, end: date) -> list[SessionDay]:
        from alpaca.trading.requests import GetCalendarRequest

        rows = self._call("alpaca.get_calendar", lambda: self._c.get_calendar(GetCalendarRequest(start=start, end=end)))
        out = []
        for r in rows:
            o, c = r.open, r.close
            if isinstance(o, time):
                o, c = datetime.combine(r.date, o), datetime.combine(r.date, c)
            o = o.replace(tzinfo=ET) if o.tzinfo is None else o
            c = c.replace(tzinfo=ET) if c.tzinfo is None else c
            out.append(SessionDay(r.date, o.astimezone(ZoneInfoUTC), c.astimezone(ZoneInfoUTC)))
        return out


ZoneInfoUTC = ZoneInfo("UTC")


def session_for(sessions: list[SessionDay], d: date) -> SessionDay | None:
    return next((s for s in sessions if s.date == d), None)


def deadline_session(sessions: list[SessionDay], entry: date, n: int) -> date:
    """Rule 3, strict reading: the entry session is day 1, so the deadline is the n-th session from it."""
    days = sorted(s.date for s in sessions if s.date >= entry)
    if len(days) < n:
        raise BrokerError(f"calendar has only {len(days)} sessions from {entry}; need {n}")
    return days[n - 1]


def calendar_window(today: date) -> tuple[date, date]:
    return today - timedelta(days=7), today + timedelta(days=14)
