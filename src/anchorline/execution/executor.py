"""M3 execution: turns approved proposals into paper orders and manages every open trade to its exit.

One call to `Executor.cycle()` does, in order (all steps are safe to repeat after a crash):
  1. take the trading lease (two workers can never trade at the same time);
  2. reconcile with the broker, which is the truth: unexplained positions are alerted (and closed if
     the policy says so), trades the broker no longer holds are closed from the broker's fills;
  3. manage open trades: adopt fills, protect unprotected shares (OCO stop + target at the broker),
     exit on the 3rd session (entry day = day 1), flatten on the final day, trim positions above 9.5%;
  4. evaluate new proposals with the deterministic risk engine and submit bracket entries.
Exits never depend on the LLM, the entry window, the kill switch or the circuit breakers.

Order ids are deterministic (`al-d<decision>-entry`, `al-t<trade>-exit-<n>`, ...), the order row is
committed BEFORE the broker call, and an unknown outcome (timeout) is resolved by looking the id up
at the broker, never by resending blindly. So a restart can never double-buy.
"""

from __future__ import annotations

import math
import os
import socket
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Callable

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from anchorline.db.models import (Alert, Decision, Instrument, Lease, NewsItem, Order, PilotAction, PortfolioSnapshot,
                                  Source, Trade)
from anchorline.execution.broker import (
    ET, Broker, BrokerError, BrokerOrder, DuplicateClientOrderId, OrderSpec, SessionDay, calendar_window,
    deadline_session, session_for,
)
from anchorline.log import get_logger
from anchorline.risk import engine
from anchorline.risk.policy import Policy, current
from anchorline.signals.rules import window_reason
from anchorline.timeutil import ensure_utc, utcnow

log = get_logger("anchorline.execution")
LEASE = "trading"
ACTIVE = ("pending_entry", "open", "exiting", "trimming")


@dataclass
class ExecConfig:
    dry_run: bool = True
    kill_switch: bool = False
    trading_start_date: date = date(2026, 12, 14)
    environment: str = "development"
    lease_seconds: int = 120
    submit_lookup_grace_s: int = 90  # how long an unknown submit stays "pending_submit" before it is failed


@dataclass
class CycleReport:
    counts: Counter = field(default_factory=Counter)
    events: list[str] = field(default_factory=list)

    def ev(self, msg: str) -> None:
        self.events.append(msg)
        log.info("exec_event", msg=msg)


def _dec(x) -> Decimal | None:
    return None if x is None else Decimal(str(x))


class Executor:
    def __init__(self, sf: sessionmaker, broker: Broker, cfg: ExecConfig, *,
                 quote: Callable[[str], engine.Quote], now: Callable[[], datetime] = utcnow,
                 holder: str | None = None, sector_lookup: Callable[[str | None], str | None] | None = None):
        self.sf, self.b, self.cfg, self.quote, self._now = sf, broker, cfg, quote, now
        self.sector_lookup = sector_lookup  # cik -> sector, cached on the instrument row
        self.holder = holder or f"{socket.gethostname()}-{os.getpid()}"
        self.rep = CycleReport()

    @property
    def now(self) -> datetime:
        return ensure_utc(self._now())

    # ------------------------------------------------------------------ lease
    def acquire(self) -> bool:
        now, exp = self.now, self.now + timedelta(seconds=self.cfg.lease_seconds)
        with self.sf() as s:
            got = s.execute(update(Lease).where(Lease.name == LEASE)
                            .where((Lease.holder == self.holder) | (Lease.expires_at < now))
                            .values(holder=self.holder, expires_at=exp)).rowcount
            if not got:
                if s.get(Lease, LEASE) is not None:
                    s.rollback()
                    return False
                s.add(Lease(name=LEASE, holder=self.holder, expires_at=exp))
                try:
                    s.commit()
                except IntegrityError:
                    return False
                return True
            s.commit()
            return True

    def release(self) -> None:
        with self.sf() as s:
            s.execute(update(Lease).where(Lease.name == LEASE, Lease.holder == self.holder)
                      .values(expires_at=self.now - timedelta(seconds=1)))
            s.commit()

    # ------------------------------------------------------------------ helpers
    def alert(self, s: Session, key: str, kind: str, msg: str, *, ticker=None, severity="warn", details=None) -> None:
        if s.scalar(select(Alert.id).where(Alert.dedup_key == key)) is None:
            s.add(Alert(dedup_key=key[:160], kind=kind, ticker=ticker, message=msg, severity=severity,
                        details=details, created_at=self.now))
            self.rep.counts[f"alert:{kind}"] += 1
            self.rep.ev(f"ALERT {kind}: {msg}")

    def _sessions(self) -> list[SessionDay]:
        a, z = calendar_window(self.now.astimezone(ET).date())
        return self.b.sessions(a, z)

    def _today(self, sessions) -> SessionDay | None:
        return session_for(sessions, self.now.astimezone(ET).date())

    def _market_open(self, sessions) -> bool:
        t = self._today(sessions)
        return bool(t and t.open <= self.now < t.close)

    def _record(self, s: Session, spec: OrderSpec, *, purpose: str, trade_id=None, decision_id=None,
                status="pending_submit") -> Order:
        row = Order(client_order_id=spec.client_order_id, trade_id=trade_id, decision_id=decision_id,
                    ticker=spec.symbol, side=spec.side, order_type=spec.type, time_in_force=spec.time_in_force,
                    order_class=spec.order_class, qty=Decimal(spec.qty), limit_price=spec.limit_price,
                    stop_price=spec.stop_loss_stop, status=status, purpose=purpose, updated_at=self.now)
        s.add(row)
        s.commit()
        return row

    def _apply(self, s: Session, row: Order, bo: BrokerOrder) -> None:
        row.broker_order_id = row.broker_order_id or bo.id
        row.status, row.filled_qty, row.filled_avg_price = bo.status, bo.filled_qty, bo.filled_avg_price
        row.submitted_at = row.submitted_at or bo.submitted_at
        row.updated_at = self.now
        for leg in bo.legs:  # bracket / OCO legs become their own rows, linked to the parent
            lr = s.scalar(select(Order).where(Order.client_order_id == leg.client_order_id))
            if lr is None:
                lr = Order(client_order_id=leg.client_order_id, broker_order_id=leg.id, trade_id=row.trade_id,
                           ticker=leg.symbol, side=leg.side, order_type=leg.type, time_in_force=row.time_in_force,
                           order_class=row.order_class, qty=leg.qty, limit_price=leg.limit_price,
                           stop_price=leg.stop_price, status=leg.status, purpose="protect", parent_id=row.id)
                s.add(lr)
            lr.status, lr.filled_qty, lr.filled_avg_price, lr.updated_at = (leg.status, leg.filled_qty,
                                                                            leg.filled_avg_price, self.now)

    def _submit(self, s: Session, row: Order, spec: OrderSpec) -> BrokerOrder | None:
        """Submit once. On an unknown outcome, look the deterministic id up instead of resending."""
        try:
            bo = self.b.submit(spec)
        except DuplicateClientOrderId:
            bo = self.b.get_by_client_id(spec.client_order_id)
        except (TimeoutError, ConnectionError, OSError) as e:
            self.rep.ev(f"submit outcome unknown for {spec.client_order_id} ({type(e).__name__}); will look it up")
            try:
                bo = self.b.get_by_client_id(spec.client_order_id)
            except Exception:  # noqa: BLE001 - stays pending_submit; resolved next cycle
                bo = None
            if bo is None:
                s.commit()
                return None
        except BrokerError as e:
            row.status, row.error, row.updated_at = "rejected", str(e)[:1000], self.now
            s.commit()
            self.rep.counts["order_rejected"] += 1
            self.rep.ev(f"broker rejected {spec.client_order_id}: {str(e)[:200]}")
            return None
        if bo is not None:
            self._apply(s, row, bo)
        s.commit()
        return bo

    def _sync(self, s: Session, row: Order) -> BrokerOrder | None:
        """Refresh one local order from the broker; resolve a pending_submit whose outcome was unknown."""
        if row.status == "dry_run":
            return None
        bo = self.b.get_by_client_id(row.client_order_id)
        if bo is None:
            if row.status == "pending_submit":
                age = (self.now - ensure_utc(row.updated_at)).total_seconds()
                if age > self.cfg.submit_lookup_grace_s:
                    row.status, row.error = "submit_failed", "not found at broker after unknown submit outcome"
                    self.rep.ev(f"{row.client_order_id}: never reached the broker; marked submit_failed")
            return None
        self._apply(s, row, bo)
        return bo

    def _orders(self, s: Session, trade: Trade, purpose: str | None = None) -> list[Order]:
        q = select(Order).where(Order.trade_id == trade.id)
        if purpose:
            q = q.where(Order.purpose == purpose)
        return list(s.scalars(q.order_by(Order.id)).all())

    # ------------------------------------------------------------------ book
    def _book(self, s: Session, acct, positions, open_orders, sessions) -> engine.Book:
        buys = {}
        for o in open_orders:
            if o.side == "buy":
                buys[o.symbol] = buys.get(o.symbol, 0.0) + float((o.qty - o.filled_qty) * (o.limit_price or 0))
        # Orders we recorded but the broker may not list yet still reserve cash (two proposals together).
        for r in s.scalars(select(Order).where(Order.side == "buy", Order.status == "pending_submit")).all():
            buys[r.ticker] = buys.get(r.ticker, 0.0) + float(r.qty * (r.limit_price or 0))
        today = self.now.astimezone(ET).date()
        start = datetime.combine(today, datetime.min.time(), ET)
        n_buys = s.scalar(select(func.count()).select_from(Trade).where(
            Trade.created_at >= start, Trade.dry_run.is_(self.cfg.dry_run))) or 0
        peak = s.scalar(select(func.max(PortfolioSnapshot.equity))) or 0
        syms = set(positions) | set(buys)
        sectors = {}
        for sym in syms:
            inst = s.scalars(select(Instrument).where(Instrument.symbol == sym).order_by(Instrument.as_of.desc())).first()
            if inst and inst.sector:
                sectors[sym] = inst.sector
        return engine.Book(equity=acct.equity, cash=acct.cash, last_equity=acct.last_equity,
                           peak_equity=max(float(peak), acct.equity),
                           positions={k: v.market_value for k, v in positions.items()},
                           open_buy_notional=buys, sectors=sectors, buys_today=int(n_buys),
                           account_blocked=acct.blocked, shorting_enabled=self.b.shorting_enabled())

    def _snapshot(self, s: Session, acct, positions) -> None:
        last = s.scalars(select(PortfolioSnapshot).order_by(PortfolioSnapshot.taken_at.desc())).first()
        if last is None or (self.now - ensure_utc(last.taken_at)) >= timedelta(minutes=15):
            spy = None
            try:  # benchmark for the dashboard's equity curve; best effort
                q = self.quote("SPY")
                if q.bid and q.ask:
                    spy = _dec((q.bid + q.ask) / 2)
            except Exception:  # noqa: BLE001
                spy = None
            s.add(PortfolioSnapshot(taken_at=self.now, kind="intraday", equity=_dec(acct.equity), cash=_dec(acct.cash),
                                    long_market_value=_dec(sum(p.market_value for p in positions.values())),
                                    spy_price=spy,
                                    positions={k: {"qty": str(v.qty), "mv": v.market_value} for k, v in positions.items()}))

    # ------------------------------------------------------------------ 2. reconcile
    def reconcile(self, s: Session, pol: Policy, positions, sessions) -> None:
        active = {t.ticker for t in s.scalars(select(Trade).where(Trade.status.in_(ACTIVE),
                                                                   Trade.dry_run.is_(False))).all()}
        for sym, p in positions.items():
            if sym in active:
                continue
            day = self.now.astimezone(ET).date().isoformat()
            self.alert(s, f"unexplained:{sym}:{day}", "unexplained_position",
                       f"{sym}: {p.qty} shares at the broker with no recorded news reason", ticker=sym,
                       severity="critical", details={"qty": str(p.qty), "market_value": p.market_value})
            if pol.close_unexplained_positions and self._market_open(sessions):
                self._close_unexplained(s, sym, p)
        s.commit()

    def _close_unexplained(self, s: Session, sym: str, p) -> None:
        working = [o for o in self.b.open_orders() if o.symbol == sym]
        for o in working:  # flat list: includes live legs of filled brackets
            self.b.cancel(o.id)
        if any(o.side == "sell" for o in working):
            return  # shares are held until the cancels settle; sell on the next cycle
        n = s.scalar(select(func.count()).select_from(Order).where(Order.ticker == sym, Order.purpose == "unexplained")) or 0
        side = "sell" if p.qty > 0 else "buy"  # a short (never opened by us) is covered: it only reduces risk
        spec = OrderSpec(f"al-x-{sym}-{self.now:%Y%m%d}-{n + 1}", sym, side, int(abs(p.qty)), "market", "day")
        row = self._record(s, spec, purpose="unexplained")
        self._submit(s, row, spec)
        self.rep.counts["unexplained_close_submitted"] += 1

    # ------------------------------------------------------------------ 3. manage trades
    def manage(self, s: Session, pol: Policy, acct, positions, sessions) -> None:
        trades = s.scalars(select(Trade).where(Trade.status.in_(ACTIVE)).order_by(Trade.id)).all()
        for t in trades:
            try:
                if t.dry_run:
                    continue
                {"pending_entry": self._m_pending, "open": self._m_open, "exiting": self._m_exiting,
                 "trimming": self._m_trimming}[t.status](s, t, pol, acct, positions, sessions)
                t.updated_at = self.now
                s.commit()
            except Exception as e:  # noqa: BLE001 - one trade's problem must not stop the others' exits
                s.rollback()
                self.rep.counts["manage_error"] += 1
                self.rep.ev(f"trade {t.id} {t.ticker}: {type(e).__name__}: {str(e)[:200]}")
                log.error("manage_error", trade=t.id, error=str(e)[:500])

    def _m_pending(self, s, t: Trade, pol, acct, positions, sessions) -> None:
        entry = self._orders(s, t, "entry")[0]
        bo = self._sync(s, entry)
        if entry.status in ("submit_failed", "rejected"):
            t.status, t.exit_reason = "cancelled", f"entry_{entry.status}"
            return
        if bo is None:
            return
        filled = bo.filled_qty
        if bo.status == "filled":
            self._opened(s, t, bo, sessions, pol)
            return
        age = (self.now - ensure_utc(entry.submitted_at or entry.updated_at)).total_seconds() / 60
        if bo.is_open and age >= pol.entry_ttl_min:
            self.b.cancel(bo.id)  # also cancels its (inactive) legs
            self.rep.ev(f"{t.ticker}: entry unfilled after {age:.0f} min; cancelling (filled {filled})")
            bo = self._sync(s, entry) or bo
        if not bo.is_open:
            if filled > 0:
                self._opened(s, t, bo, sessions, pol)  # partial fill: legs never activated -> protect next step
                self.rep.ev(f"{t.ticker}: partial entry {filled}/{bo.qty}; protecting the filled shares")
            else:
                t.status, t.exit_reason = "cancelled", f"entry_{bo.status}"

    def _opened(self, s, t: Trade, bo: BrokerOrder, sessions, pol: Policy) -> None:
        t.status, t.entry_qty, t.current_qty = "open", bo.filled_qty, bo.filled_qty
        t.entry_avg_price, t.entered_at = bo.filled_avg_price, bo.filled_at or self.now
        # Day 1 is the day the broker filled it, even if we only notice later (e.g. after a restart).
        t.entry_session_date = ensure_utc(bo.filled_at or self.now).astimezone(ET).date()
        t.exit_deadline_session = deadline_session(sessions, t.entry_session_date, 3)
        d = s.get(Decision, t.decision_id)
        planned = max(1, min(pol.max_holding_sessions, (d.planned_holding_days if d else None) or 3))
        if t.entry_session_date >= pol.final_day:  # last day: an entry must be closable that same day
            planned = 1
        t.planned_exit_date = deadline_session(sessions, t.entry_session_date, planned)
        self.rep.counts["entries_filled"] += 1

    def _working_protection(self, s, t) -> list[Order]:
        return [o for o in self._orders(s, t) if o.purpose == "protect" and o.status not in
                ("filled", "canceled", "expired", "rejected", "replaced", "submit_failed", "done_for_day")]

    def _sync_all(self, s, t) -> None:
        for o in self._orders(s, t):
            if o.parent_id is None and o.status not in ("filled", "canceled", "expired", "rejected", "submit_failed",
                                                        "dry_run", "replaced"):
                self._sync(s, o)
            elif o.parent_id is None and o.order_class in ("bracket", "oco"):
                # parent final but legs may still be live
                if any(x.status not in ("filled", "canceled", "expired", "rejected") for x in
                       s.scalars(select(Order).where(Order.parent_id == o.id)).all()):
                    self._sync(s, o)

    def _closed(self, s, t: Trade, reason: str, px: Decimal | None, qty: Decimal | None) -> None:
        t.status, t.exit_reason, t.exited_at = "closed", reason, self.now
        t.exit_qty, t.exit_avg_price, t.current_qty = qty or t.entry_qty, px, Decimal(0)
        if px is not None and t.entry_avg_price:
            t.realized_pnl = (px - t.entry_avg_price) * (qty or t.entry_qty)
            t.return_pct = (px / t.entry_avg_price - 1)
        self.rep.counts[f"closed:{reason}"] += 1
        self.rep.ev(f"{t.ticker}: closed ({reason}) at {px}")

    def _filled_sells(self, s, t) -> list[Order]:
        return [o for o in self._orders(s, t) if o.side == "sell" and (o.filled_qty or 0) > 0]

    def _flat(self, s, t, positions) -> bool:
        """Broker holds none of this trade any more: close it from the fills that did it."""
        if t.ticker in positions and positions[t.ticker].qty > 0:
            return False
        sells = self._filled_sells(s, t)
        if sells:
            q = sum(o.filled_qty for o in sells)
            px = sum(o.filled_qty * o.filled_avg_price for o in sells) / q
            last = sells[-1]
            reason = t.exit_reason or ("stop" if last.order_type == "stop" else "target" if last.purpose == "protect"
                                       else "exit")
            self._closed(s, t, reason, px, q)
        else:
            self.alert(s, f"flat_without_fill:{t.id}", "position_missing", f"{t.ticker}: trade {t.id} has no "
                       f"position at the broker and no recorded sell fill", ticker=t.ticker, severity="critical")
            self._closed(s, t, "broker_flat_unexplained", None, None)
        return True

    def _policy_exit(self, s, t: Trade, pol: Policy, sessions) -> str | None:
        """Exits ordered by the squad (M6): an explicit sell, a ban, or a shorter holding period."""
        acts = s.scalars(select(PilotAction).where(PilotAction.created_at >= ensure_utc(t.created_at))).all()
        for a in acts:
            if a.kind == "sell_all" or (a.kind == "sell_ticker" and (a.ticker or "").upper() == t.ticker):
                return f"instruction:{a.id}"
        if t.ticker not in pol.ban_exempt_tickers:
            if t.ticker in pol.banned_tickers:
                return "policy_ticker_banned"
            if pol.allowed_tickers and t.ticker not in pol.allowed_tickers:
                return "policy_ticker_not_allowed"
            if pol.banned_sectors or pol.allowed_sectors:
                inst = s.scalars(select(Instrument).where(Instrument.symbol == t.ticker)
                                 .order_by(Instrument.as_of.desc())).first()
                sector = (inst.sector if inst else None) or "unknown"
                if sector in pol.banned_sectors:
                    return "policy_sector_banned"
                if pol.allowed_sectors and sector not in pol.allowed_sectors:
                    return "policy_sector_not_allowed"
        if pol.max_holding_sessions < 3 and t.entry_session_date:
            try:
                dl = deadline_session(sessions, t.entry_session_date, pol.max_holding_sessions)
            except BrokerError:
                return None
            et = self.now.astimezone(ET)
            if et.date() > dl or (et.date() == dl and et.time() >= pol.time_exit_start_et):
                return "policy_holding_period"
        return None

    def _exit_due(self, t: Trade, pol: Policy, sessions) -> str | None:
        et = self.now.astimezone(ET)
        if et.date() > pol.final_day or (et.date() == pol.final_day and et.time() >= pol.final_day_flatten_et):
            return "final"  # after the pilot anything still held is sold at once
        if t.exit_deadline_session and et.date() > t.exit_deadline_session:
            return "time_overdue"
        if t.exit_deadline_session and et.date() == t.exit_deadline_session and et.time() >= pol.time_exit_start_et:
            return "time"
        # Planned holding (1-3 sessions, from the decision) ends earlier than the hard 3-session deadline.
        if t.planned_exit_date and et.date() >= t.planned_exit_date and et.time() >= pol.time_exit_start_et:
            return "planned"
        return None

    def _m_open(self, s, t: Trade, pol, acct, positions, sessions) -> None:
        self._sync_all(s, t)
        if self._flat(s, t, positions):
            return
        held = positions[t.ticker].qty
        if held != t.current_qty:
            self.rep.ev(f"{t.ticker}: broker holds {held}, record said {t.current_qty}; broker wins")
            t.current_qty = held
        why = self._policy_exit(s, t, pol, sessions) or self._exit_due(t, pol, sessions)
        if why:
            t.status, t.exit_reason = "exiting", why
            self.rep.ev(f"{t.ticker}: exit due ({why}); cancelling protection then selling")
            self._m_exiting(s, t, pol, acct, positions, sessions)
            return
        mv = positions[t.ticker].market_value
        if acct.equity > 0 and mv / acct.equity * 100 > pol.trim_trigger_pct:
            t.status = "trimming"
            self.rep.ev(f"{t.ticker}: {mv / acct.equity * 100:.2f}% of equity > {pol.trim_trigger_pct}%; trimming")
            self._m_trimming(s, t, pol, acct, positions, sessions)
            return
        self._ensure_protection(s, t, pol, positions, sessions)

    def _ensure_protection(self, s, t: Trade, pol, positions, sessions) -> None:
        work = self._working_protection(s, t)
        stops = [o for o in work if o.order_type == "stop"]
        covered = sum(o.qty - (o.filled_qty or 0) for o in stops)
        if covered >= t.current_qty or not self._market_open(sessions):
            return
        if work:  # wrong size (e.g. after a trim): cancel, re-place next cycle once cancelled
            for o in work:
                if o.broker_order_id:
                    self.b.cancel(o.broker_order_id)
            self._sync_all(s, t)
            return
        t.protect_attempts += 1
        spec = OrderSpec(f"al-t{t.id}-protect-{t.protect_attempts}", t.ticker, "sell", int(t.current_qty), "limit", "gtc",
                         order_class="oco", take_profit_limit=_dec(t.take_profit_price), stop_loss_stop=_dec(t.stop_price))
        row = self._record(s, spec, purpose="protect", trade_id=t.id)
        if self._submit(s, row, spec) is not None:
            self.rep.counts["protection_placed"] += 1
            self.rep.ev(f"{t.ticker}: protective OCO placed for {spec.qty} (stop {t.stop_price}, target {t.take_profit_price})")

    def _cancel_protection(self, s, t) -> bool:
        """True once no protective order is working. Cancelling one leg cancels its group at Alpaca."""
        self._sync_all(s, t)
        work = self._working_protection(s, t)
        for o in work:
            if o.broker_order_id and o.status != "pending_cancel":
                self.b.cancel(o.broker_order_id)
        if work:
            self._sync_all(s, t)
            work = self._working_protection(s, t)
        return not work

    def _m_exiting(self, s, t: Trade, pol, acct, positions, sessions) -> None:
        if not self._cancel_protection(s, t):
            return  # wait until the broker confirms the cancel (shares are held until then)
        if self._flat(s, t, positions) or not self._market_open(sessions):
            return
        exits = [o for o in self._orders(s, t, "exit")]
        live = [o for o in exits if o.status not in ("filled", "canceled", "expired", "rejected", "submit_failed")]
        for o in live:
            bo = self._sync(s, o)
            if bo and bo.status == "filled":
                self._flat(s, t, self.b.positions())  # fresh from the broker: the cycle's snapshot predates the fill
                return
            if bo is None or not bo.is_open:
                continue  # cancelled / expired / failed: a new attempt is submitted below
            age = (self.now - ensure_utc(o.submitted_at or o.updated_at)).total_seconds() / 60
            if age >= pol.exit_ttl_min:
                self.b.cancel(bo.id)
                self.alert(s, f"exit_slow:{t.id}:{o.id}", "exit_not_filling",
                           f"{t.ticker}: exit order unfilled after {age:.0f} min (halted?); retrying", ticker=t.ticker)
                self._sync(s, o)
            return
        positions = self.b.positions()
        if self._flat(s, t, positions):
            return
        qty = int(positions[t.ticker].qty)
        t.exit_attempts += 1
        spec = OrderSpec(f"al-t{t.id}-exit-{t.exit_attempts}", t.ticker, "sell", qty, "market", "day")
        row = self._record(s, spec, purpose="exit", trade_id=t.id)
        bo = self._submit(s, row, spec)
        self.rep.counts["exit_submitted"] += 1
        if bo is not None and bo.status == "filled" and bo.filled_qty >= qty:
            self._flat(s, t, {})

    def _m_trimming(self, s, t: Trade, pol, acct, positions, sessions) -> None:
        why = self._policy_exit(s, t, pol, sessions) or self._exit_due(t, pol, sessions)
        if why:  # an exit outranks a trim: cancel any working trim sell, then sell everything
            pending = False
            for o in self._orders(s, t, "trim"):
                if o.status in ("filled", "canceled", "expired", "rejected", "submit_failed"):
                    continue
                bo = self._sync(s, o)
                if bo is not None and bo.is_open:
                    self.b.cancel(bo.id)
                    self._sync(s, o)
                    pending = True
            t.status, t.exit_reason = "exiting", why
            self.rep.ev(f"{t.ticker}: exit due ({why}) while trimming; cancelling the trim then selling")
            if not pending:
                self._m_exiting(s, t, pol, acct, positions, sessions)
            return
        if not self._cancel_protection(s, t):
            return
        if self._flat(s, t, positions) or not self._market_open(sessions):
            return
        trims = self._orders(s, t, "trim")
        live = [o for o in trims if o.status not in ("filled", "canceled", "expired", "rejected", "submit_failed")]
        for o in live:
            bo = self._sync(s, o)
            if bo is not None and not bo.is_open:
                break
            return
        p = positions[t.ticker]
        done = [o for o in trims if o.status == "filled" and ensure_utc(o.updated_at) >= self.now - timedelta(minutes=30)]
        mv_target = acct.equity * pol.target_position_pct / 100
        if done or p.market_value <= acct.equity * pol.trim_trigger_pct / 100:
            fresh = self.b.positions()  # the cycle's snapshot can predate the trim fill
            if self._flat(s, t, fresh):
                return
            t.status, t.current_qty = "open", fresh[t.ticker].qty  # protection re-placed for the new size
            self._ensure_protection(s, t, pol, fresh, sessions)
            return
        q = math.ceil((p.market_value - mv_target) / p.current_price) if p.current_price > 0 else 0
        q = min(q, int(p.qty))
        if q < 1:
            t.status = "open"
            return
        n = len(trims) + 1
        spec = OrderSpec(f"al-t{t.id}-trim-{n}", t.ticker, "sell", q, "market", "day")
        row = self._record(s, spec, purpose="trim", trade_id=t.id)
        if self._submit(s, row, spec) is not None:
            self.rep.counts["trim_submitted"] += 1
            self.rep.ev(f"{t.ticker}: trim sell {q} toward {pol.target_position_pct}% of equity")

    # ------------------------------------------------------------------ 4. entries
    def _proposal(self, s, d: Decision) -> tuple[engine.Proposal, list[tuple[NewsItem, Source]], Instrument | None]:
        ids = (d.news_item_ids or {}).get("ids", [])
        news = s.execute(select(NewsItem, Source).join(Source, Source.id == NewsItem.source_id)
                         .where(NewsItem.id.in_(ids))).all() if ids else []
        linkable = bool(news) and all(n.url and n.headline and n.published_at and src.name for n, src in news)
        inst = s.scalars(select(Instrument).where(Instrument.symbol == d.ticker).order_by(Instrument.as_of.desc())).first()
        if inst is not None and inst.sector is None and self.sector_lookup is not None:
            inst.sector = self.sector_lookup(inst.cik)
        p = engine.Proposal(
            decision_id=d.id, ticker=d.ticker, score=float(d.score or 0), reference_price=float(d.reference_price or 0),
            stop_loss_pct=float(d.stop_loss_pct or 0), take_profit_pct=float(d.take_profit_pct or 0),
            created_at=ensure_utc(d.created_at), has_linkable_news=linkable,
            eligible=inst.eligible if inst else None, last_close=float(inst.last_close) if inst and inst.last_close else None,
            adv20_usd=float(inst.adv20_usd) if inst and inst.adv20_usd else None, sector=inst.sector if inst else None,
            mode=d.mode, source_keys=tuple(sorted({src.key for _, src in news})))
        return p, news, inst

    def enter(self, s: Session, pol: Policy, pol_id: int, acct, positions, sessions) -> None:
        props = s.scalars(select(Decision).where(Decision.action == "buy", Decision.status == "proposed",
                                                 Decision.mode == "live", Decision.risk_at.is_(None))
                          .order_by(Decision.score.desc(), Decision.id)).all()
        if not props:
            return
        today = self._today(sessions)
        why = window_reason(self.now, today.open if today else None, today.close if today else None,
                            trading_start_date=self.cfg.trading_start_date, environment=self.cfg.environment,
                            kill_switch=self.cfg.kill_switch, final_day=pol.final_day,
                            final_day_cutoff_et=pol.final_day_entry_cutoff_et)
        gates = engine.Gates(now=self.now, kill_switch=self.cfg.kill_switch, window_reason=why, dry_run=self.cfg.dry_run)
        book = self._book(s, acct, positions, self.b.open_orders(), sessions)
        for d in props:
            p, news, inst = self._proposal(s, d)
            try:
                q = self.quote(d.ticker) if why is None else engine.Quote(None, None, None)
            except Exception as e:  # noqa: BLE001 - no quote = no entry
                self.rep.ev(f"{d.ticker}: quote failed ({type(e).__name__})")
                q = engine.Quote(None, None, None)
            rr = engine.evaluate(p, q, book, gates, pol)
            if why is not None and set(rr.reasons) <= {"entry_window_open", "quote_present", "quote_fresh",
                                                        "max_spread", "max_chase_vs_decision"}:
                # Window closed is temporary: leave the proposal for the next cycle while it is fresh.
                age = (self.now - ensure_utc(d.created_at)).total_seconds() / 60
                if age <= pol.max_proposal_age_min:
                    self.rep.counts[f"deferred:{why}"] += 1
                    continue
            d.risk, d.risk_at, d.policy_version_id = {**rr.as_dict(), "policy_version_id": pol_id}, self.now, pol_id
            if rr.verdict == "rejected":
                d.status = "rejected"
                d.reason = f"{d.reason or ''} | risk: {', '.join(rr.reasons)}"[:2000]
                self.rep.counts["risk_rejected"] += 1
                self.rep.ev(f"{d.ticker}: risk REJECTED ({', '.join(rr.reasons)})")
                s.commit()
                continue
            d.status = rr.verdict
            self._open_trade(s, d, rr, news, pol_id, sessions, pol.max_holding_sessions)
            book.open_buy_notional[d.ticker] = rr.qty * float(rr.limit_price)
            book.buys_today += 1
            if inst and inst.sector:
                book.sectors[d.ticker] = inst.sector

    def _open_trade(self, s, d: Decision, rr: engine.RiskResult, news, pol_id: int, sessions, hold: int = 3) -> None:
        lead_news, lead_src = max(news, key=lambda x: x[0].published_at)
        entry_day = self.now.astimezone(ET).date()
        try:
            deadline = deadline_session(sessions, entry_day, hold)
        except BrokerError:
            deadline = entry_day + timedelta(days=5)
        t = Trade(decision_id=d.id, ticker=d.ticker, status="pending_entry", headline=lead_news.headline,
                  source_name=lead_src.name, news_url=lead_news.url, news_published_at=lead_news.published_at,
                  thesis=d.thesis or "", planned_exit_date=deadline, exit_deadline_session=deadline,
                  stop_price=rr.stop_price, take_profit_price=rr.take_profit_price, policy_version_id=pol_id,
                  dry_run=self.cfg.dry_run, created_at=self.now, updated_at=self.now)
        s.add(t)
        s.flush()
        spec = OrderSpec(f"al-d{d.id}-entry", d.ticker, "buy", rr.qty, "limit", "gtc", order_class="bracket",
                         limit_price=rr.limit_price, take_profit_limit=rr.take_profit_price,
                         stop_loss_stop=rr.stop_price)
        if self.cfg.dry_run:
            self._record(s, spec, purpose="entry", trade_id=t.id, decision_id=d.id, status="dry_run")
            t.status = "dry_run"
            s.commit()
            self.rep.counts["dry_run_entries"] += 1
            self.rep.ev(f"DRY RUN {d.ticker}: would buy {rr.qty} @ {rr.limit_price} limit, stop {rr.stop_price}, "
                        f"target {rr.take_profit_price} ({rr.verdict}, binding {rr.binding})")
            return
        row = self._record(s, spec, purpose="entry", trade_id=t.id, decision_id=d.id)
        bo = self._submit(s, row, spec)
        self.rep.counts["entries_submitted"] += 1
        self.rep.ev(f"{d.ticker}: bracket buy {rr.qty} @ {rr.limit_price} (stop {rr.stop_price}, target "
                    f"{rr.take_profit_price}) -> {bo.status if bo else row.status}")
        if row.status == "rejected":
            t.status, t.exit_reason = "cancelled", "entry_rejected"
            s.commit()

    # ------------------------------------------------------------------ cycle
    def cycle(self) -> CycleReport:
        self.rep = CycleReport()
        if not self.acquire():
            self.rep.counts["lease_held_elsewhere"] += 1
            return self.rep
        try:
            sessions = self._sessions()
            acct = self.b.account()
            positions = self.b.positions()
            with self.sf() as s:
                pol, pol_id = current(s, now=self.now)
                self._snapshot(s, acct, positions)
                s.commit()
                self.reconcile(s, pol, positions, sessions)
                self.manage(s, pol, acct, positions, sessions)
                acct, positions = self.b.account(), self.b.positions()  # fresh numbers after exits/trims
                self.enter(s, pol, pol_id, acct, positions, sessions)
                s.commit()
        except Exception as e:  # noqa: BLE001 - logged; next cycle retries everything
            self.rep.counts["cycle_error"] += 1
            self.rep.ev(f"cycle error: {type(e).__name__}: {str(e)[:300]}")
            log.error("cycle_error", error=str(e)[:500])
        finally:
            self.release()
        return self.rep
