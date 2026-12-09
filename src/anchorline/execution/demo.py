"""OFFLINE end-to-end demo: M2 proposals -> M3 risk engine -> FAKE broker -> protection -> 3-day exit.

Everything is simulated in memory: a scripted stand-in for Gemini, fake prices and a fake broker with
a fake clock. No network, no credentials, no orders anywhere real.
"""

from __future__ import annotations

from datetime import date, datetime, time, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import select

from anchorline.db.models import Alert, Decision, Instrument, Trade
from anchorline.execution.executor import ExecConfig, Executor
from anchorline.execution.fake import FakeBroker
from anchorline.risk import engine
from anchorline.signals.demo import DEMO_NOW, run_demo

ET = ZoneInfo("America/New_York")


def run_exec_demo(keep: dict | None = None) -> list[str]:
    """`keep`, if given, receives the in-memory session factory, fake broker and clock (report previews)."""
    sf, rep, _ = run_demo(mode="live")
    out = [f"M2 (scripted model): {len(rep.proposals)} buy proposal(s) from the demo news."]
    clock = {"t": DEMO_NOW}
    broker = FakeBroker(cash=100_000, prices={"ACME": 50.20, "BOLT": 106.0, "CRUX": 30.1}, now=lambda: clock["t"])
    with sf() as s:
        for sym in ("ACME", "BOLT", "CRUX"):
            s.add(Instrument(symbol=sym, as_of=DEMO_NOW.date(), eligible=True, last_close=Decimal("50"),
                             adv20_usd=Decimal("150000000"), sector="Manufacturing", exchange="NYSE", checked_at=DEMO_NOW))
        s.commit()

    def quote(sym):
        px = float(broker.prices[sym])
        return engine.Quote(bid=round(px - 0.01, 2), ask=round(px + 0.01, 2), time=clock["t"])

    def step(label: str, when: datetime | None = None, price: float | None = None) -> None:
        if when:
            clock["t"] = when
        if price is not None:
            broker.prices["ACME"] = Decimal(str(price))
        broker.tick()
        r = Executor(sf, broker, ExecConfig(dry_run=False), quote=quote, now=lambda: clock["t"], holder="demo").cycle()
        et = clock["t"].astimezone(ET)
        out.append(f"\n[{et:%a %d %b %H:%M} ET] {label}")
        out.extend(f"  - {e}" for e in r.events)
        a = broker.account()
        out.append(f"  account: equity ${a.equity:,.2f}, cash ${a.cash:,.2f}, positions "
                   f"{ {k: str(v.qty) for k, v in broker.positions().items()} or 'none'}")

    def at(d: date, hh: int, mm: int = 0) -> datetime:
        return datetime.combine(d, time(hh, mm), ET).astimezone(timezone.utc)

    step("cycle 1: risk engine + bracket entry")
    step("cycle 2: fill adopted, stop/target live at the broker", at(date(2026, 12, 15), 11, 1))
    step("day 2: price up, hold (deadline is day 3)", at(date(2026, 12, 16), 14, 0), 51.10)
    step("day 3, 15:01 ET: time exit -> cancel legs, then sell", at(date(2026, 12, 17), 15, 1))
    step("next cycle: exit fill adopted", at(date(2026, 12, 17), 15, 2))
    with sf() as s:
        out.append("\nDecisions after the risk engine:")
        for d in s.scalars(select(Decision).where(Decision.risk.is_not(None))).all():
            r = d.risk
            out.append(f"  {d.ticker}: {d.status} qty={r['qty']} binding={r['binding']} reasons={r['reasons'] or '-'}")
        out.append("Trades:")
        for t in s.scalars(select(Trade)).all():
            out.append(f"  {t.ticker}: {t.status} entry {t.entry_qty} @ {t.entry_avg_price} on {t.entry_session_date}, "
                       f"exit {t.exit_qty} @ {t.exit_avg_price} ({t.exit_reason}), deadline {t.exit_deadline_session}, "
                       f"P&L {t.realized_pnl}")
            out.append(f"    reason: {t.headline[:90]} | {t.source_name} | {t.news_url}")
        n_alerts = len(s.scalars(select(Alert)).all())
    out.append(f"Alerts: {n_alerts}. Real orders placed: 0 (fake broker).")
    if keep is not None:
        keep.update(sf=sf, broker=broker, clock=clock)
    return out
