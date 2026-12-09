"""In-memory broker for tests and the offline demo. Never touches the network.

Models the Alpaca behaviours the executor must handle: bracket legs that activate only after the
entry fills, one leg filling or being cancelled cancels the group, shares held by open sell orders
cannot be sold again ("insufficient qty available"), duplicate client_order_id rejected, partial
fills, halted symbols, outright rejects, and a timeout AFTER the broker accepted the order.
"""

from __future__ import annotations

import itertools
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from anchorline.execution.broker import (
    AccountView, BrokerError, BrokerOrder, DuplicateClientOrderId, OrderSpec, PositionView, SessionDay,
)

ET = ZoneInfo("America/New_York")


def weekday_sessions(start: date, end: date, holidays: set[date] = frozenset()) -> list[SessionDay]:
    out, d = [], start
    while d <= end:
        if d.weekday() < 5 and d not in holidays:
            o = datetime.combine(d, time(9, 30), ET).astimezone(timezone.utc)
            out.append(SessionDay(d, o, o + timedelta(hours=6, minutes=30)))
        d += timedelta(days=1)
    return out


class FakeBroker:
    def __init__(self, cash: float = 100_000.0, prices: dict[str, float] | None = None, *, now=None,
                 holidays: set[date] = frozenset()):
        self.cash = Decimal(str(cash))
        self.last_equity = float(cash)
        self.prices = {k: Decimal(str(v)) for k, v in (prices or {}).items()}
        self.qty: dict[str, Decimal] = {}
        self.cost: dict[str, Decimal] = {}
        self.orders: dict[str, BrokerOrder] = {}  # id -> order (legs stored separately too)
        self.parent_of: dict[str, str] = {}
        self.ids = itertools.count(1)
        self.halted: set[str] = set()
        self.reject: dict[str, str] = {}
        self.partial: dict[str, float] = {}  # symbol -> fraction filled on the first fill, rest never
        self.timeout_after_accept = 0  # next N submits are accepted, then raise TimeoutError
        self.timeout_before_accept = 0  # next N submits are lost in transit (never reach the broker)
        self.fail_calls: dict[str, int] = {}  # method -> number of upcoming failures
        self.blocked = False
        self.shorting = False
        self.holidays = holidays
        self.now = now or (lambda: datetime.now(timezone.utc))
        self.submits: list[OrderSpec] = []
        self.cancels: list[str] = []

    # ------------------------------------------------------------------ helpers
    def _maybe_fail(self, name: str) -> None:
        if self.fail_calls.get(name, 0) > 0:
            self.fail_calls[name] -= 1
            raise BrokerError(f"simulated {name} failure")

    def _market_open(self) -> bool:
        n = self.now()
        return any(s.open <= n < s.close for s in self.sessions(n.date() - timedelta(days=1), n.date() + timedelta(days=1)))

    def _new(self, spec_or: dict) -> BrokerOrder:
        oid = f"o{next(self.ids)}"
        o = BrokerOrder(id=oid, submitted_at=self.now(), filled_qty=Decimal(0), filled_avg_price=None, **spec_or)
        self.orders[oid] = o
        return o

    def _held_for_sells(self, sym: str) -> Decimal:
        held = Decimal(0)
        for o in self.orders.values():
            if o.symbol == sym and o.side == "sell" and o.is_open and o.id not in self.parent_of:
                # one OCO group holds its qty once (stop leg is a child of the take-profit parent)
                held += o.qty - o.filled_qty
            if o.symbol == sym and o.side == "sell" and o.is_open and o.id in self.parent_of:
                parent = self.orders[self.parent_of[o.id]]
                if parent.side == "buy":  # bracket legs: hold once, via the stop leg
                    if o.type == "stop":
                        held += o.qty - o.filled_qty
        return held

    def _fill(self, o: BrokerOrder, qty: Decimal, px: Decimal) -> None:
        prev = o.filled_qty
        o.filled_avg_price = ((o.filled_avg_price or Decimal(0)) * prev + px * qty) / (prev + qty)
        o.filled_qty = prev + qty
        o.status = "filled" if o.filled_qty >= o.qty else "partially_filled"
        o.filled_at = self.now()
        sign = 1 if o.side == "buy" else -1
        self.qty[o.symbol] = self.qty.get(o.symbol, Decimal(0)) + sign * qty
        self.cash -= sign * qty * px
        if sign > 0:
            self.cost[o.symbol] = self.cost.get(o.symbol, Decimal(0)) + qty * px
        if self.qty[o.symbol] == 0:
            self.qty.pop(o.symbol)
            self.cost.pop(o.symbol, None)
        if o.status == "filled":
            for leg in o.legs:
                if o.side == "buy" and leg.status == "held":
                    leg.status = "new"
            if o.id in self.parent_of or (o.legs and o.side == "sell"):
                self._cancel_group(o, keep=o.id)

    def _group(self, o: BrokerOrder) -> list[BrokerOrder]:
        root = self.orders[self.parent_of[o.id]] if o.id in self.parent_of else o
        return [root, *root.legs]

    def _cancel_group(self, o: BrokerOrder, keep: str | None = None) -> None:
        for x in self._group(o):
            if x.id != keep and x.is_open:  # a filled entry is final; its open legs get cancelled
                x.status = "canceled"

    def tick(self) -> None:
        """Advance the simulated market once: fill whatever the current prices allow."""
        if not self._market_open():
            return
        for o in list(self.orders.values()):
            if not o.is_open or o.status == "held" or o.symbol in self.halted:
                continue
            px = self.prices.get(o.symbol)
            if px is None:
                continue
            left = o.qty - o.filled_qty
            if o.side == "buy" and (o.type == "market" or (o.limit_price is not None and px <= o.limit_price)):
                frac = self.partial.pop(o.symbol, None)
                q = Decimal(int(o.qty * Decimal(str(frac)))) if frac is not None else left
                if q > 0:
                    self._fill(o, min(q, left), px if o.type == "market" else min(px, o.limit_price))
            elif o.side == "sell":
                if o.type == "market" or (o.type == "limit" and px >= o.limit_price):
                    self._fill(o, left, px if o.type == "market" else max(px, o.limit_price))
                elif o.type == "stop" and px <= o.stop_price:
                    self._fill(o, left, px)

    # ------------------------------------------------------------------ Broker interface
    def account(self) -> AccountView:
        self._maybe_fail("account")
        mv = sum(q * self.prices.get(s, Decimal(0)) for s, q in self.qty.items())
        return AccountView(float(self.cash + mv), float(self.cash), self.last_equity, self.blocked)

    def shorting_enabled(self) -> bool | None:
        return self.shorting

    def positions(self) -> dict[str, PositionView]:
        self._maybe_fail("positions")
        out = {}
        for s, q in self.qty.items():
            px = self.prices.get(s, Decimal(0))
            out[s] = PositionView(s, q, float(q * px), float(self.cost.get(s, Decimal(0)) / q) if q else 0.0, float(px))
        return out

    def open_orders(self) -> list[BrokerOrder]:
        return [replace(o, legs=[]) for o in self.orders.values() if o.is_open]  # flat, like nested=false

    def recent_orders(self, symbol: str, after: datetime) -> list[BrokerOrder]:
        return [o for o in self.orders.values() if o.symbol == symbol and o.id not in self.parent_of
                and (o.submitted_at or after) >= after]

    def get_by_client_id(self, client_order_id: str) -> BrokerOrder | None:
        self._maybe_fail("get_by_client_id")
        return next((o for o in self.orders.values() if o.client_order_id == client_order_id), None)

    def submit(self, spec: OrderSpec) -> BrokerOrder:
        self._maybe_fail("submit")
        if self.timeout_before_accept > 0:
            self.timeout_before_accept -= 1
            raise TimeoutError("simulated timeout before the broker received the order")
        self.submits.append(spec)
        if any(o.client_order_id == spec.client_order_id for o in self.orders.values()):
            raise DuplicateClientOrderId(f"client_order_id {spec.client_order_id} must be unique")
        if spec.symbol in self.reject:
            raise BrokerError(self.reject[spec.symbol])
        if spec.side == "buy" and self.blocked:
            raise BrokerError("account is blocked")
        if spec.side == "buy" and spec.limit_price is not None and Decimal(spec.qty) * spec.limit_price > self.cash:
            raise BrokerError("insufficient buying power (cash)")
        if spec.side == "sell":
            avail = self.qty.get(spec.symbol, Decimal(0)) - self._held_for_sells(spec.symbol)
            if spec.qty > avail:
                raise BrokerError(f"insufficient qty available for order (requested: {spec.qty}, available: {avail})")
        base = dict(client_order_id=spec.client_order_id, symbol=spec.symbol, side=spec.side, qty=Decimal(spec.qty),
                    type=spec.type, order_class=spec.order_class, status="new",
                    limit_price=spec.limit_price if spec.order_class != "oco" else spec.take_profit_limit)
        o = self._new(base)
        if spec.order_class in ("bracket", "oco"):
            leg_status = "held" if spec.order_class == "bracket" else "new"
            tp = self._new(dict(client_order_id=f"{spec.client_order_id}#tp", symbol=spec.symbol, side="sell",
                                qty=Decimal(spec.qty), type="limit", order_class=spec.order_class, status=leg_status,
                                limit_price=spec.take_profit_limit))
            sl = self._new(dict(client_order_id=f"{spec.client_order_id}#sl", symbol=spec.symbol, side="sell",
                                qty=Decimal(spec.qty), type="stop", order_class=spec.order_class, status=leg_status,
                                stop_price=spec.stop_loss_stop))
            legs = [tp, sl] if spec.order_class == "bracket" else [sl]
            if spec.order_class == "oco":
                o.type = "limit"
                self.orders.pop(tp.id)
            for leg in legs:
                self.parent_of[leg.id] = o.id
            o.legs = legs
        self.tick()
        if self.timeout_after_accept > 0:
            self.timeout_after_accept -= 1
            raise TimeoutError("simulated timeout after the broker accepted the order")
        return o

    def cancel(self, order_id: str) -> None:
        self._maybe_fail("cancel")
        self.cancels.append(order_id)
        o = self.orders.get(order_id)
        if o is None:
            raise BrokerError("order not found")
        if not o.is_open:
            return
        self._cancel_group(o)
        if o.is_open:
            o.status = "canceled"

    def sessions(self, start: date, end: date) -> list[SessionDay]:
        return weekday_sessions(start, end, self.holidays)
