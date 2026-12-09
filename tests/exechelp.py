"""Helpers for M3 tests: a DB with news-backed proposals, a fake broker and a shared fake clock."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from anchorline.db.models import Decision, Instrument, NewsItem, Source, Trade
from anchorline.execution.executor import ExecConfig, Executor
from anchorline.execution.fake import FakeBroker
from anchorline.risk import engine
from newshelp import make_db

T0 = datetime(2026, 12, 15, 16, 0, tzinfo=timezone.utc)  # Tue 11:00 ET


class Clock:
    def __init__(self, t: datetime = T0):
        self.t = t

    def __call__(self) -> datetime:
        return self.t

    def advance(self, **kw) -> None:
        self.t += timedelta(**kw)

    def set_et(self, d: date, hh: int, mm: int = 0) -> None:
        from zoneinfo import ZoneInfo

        self.t = datetime(d.year, d.month, d.day, hh, mm, tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc)


class World:
    def __init__(self, prices: dict[str, float] | None = None, cash: float = 100_000.0, **cfg):
        self.clock = Clock()
        self.sf = make_db()
        self.broker = FakeBroker(cash=cash, prices=prices or {"ACME": 100.0}, now=self.clock)
        self.cfg = ExecConfig(dry_run=cfg.pop("dry_run", False), kill_switch=cfg.pop("kill_switch", False), **cfg)
        with self.sf() as s:
            src = Source(key="sec_8k", name="SEC EDGAR 8-K", kind="filing", trust_prior=0.9, trust_score=0.9)
            s.add(src)
            s.commit()
            self.src = src.id

    def quote(self, sym: str) -> engine.Quote:
        px = float(self.broker.prices[sym])
        return engine.Quote(bid=round(px - 0.02, 2), ask=round(px + 0.02, 2), time=self.clock())

    def executor(self, holder: str = "test-worker") -> Executor:
        return Executor(self.sf, self.broker, self.cfg, quote=self.quote, now=self.clock, holder=holder)

    def cycle(self, n: int = 1):
        rep = None
        for _ in range(n):
            self.broker.tick()
            rep = self.executor().cycle()
        return rep

    def instrument(self, sym: str, *, sector="Manufacturing", eligible=True, last_close=100.0, adv=200e6) -> None:
        from sqlalchemy import select

        with self.sf() as s:
            if s.scalar(select(Instrument.id).where(Instrument.symbol == sym)) is not None:
                return
            s.add(Instrument(symbol=sym, as_of=self.clock().date(), eligible=eligible, last_close=Decimal(str(last_close)),
                             adv20_usd=Decimal(str(adv)), sector=sector, exchange="NASDAQ", checked_at=self.clock()))
            s.commit()

    def propose(self, sym: str = "ACME", *, score=0.66, ref=100.0, sl=4.0, tp=8.0, age_min=2, mode="live",
                sector="Manufacturing", with_news=True, planned=3, **inst) -> int:
        if sym not in self.broker.prices:
            self.broker.prices[sym] = Decimal(str(ref))
        self.instrument(sym, sector=sector, **inst)
        with self.sf() as s:
            ids = []
            if with_news:
                n = NewsItem(source_id=self.src, external_id=f"{sym}-{age_min}-{score}", url=f"https://example.test/{sym}/{age_min}/{score}",
                             headline=f"{sym} files 8-K: Item 2.02 Results", tickers={"symbols": [sym]},
                             event_type="earnings", published_at=self.clock() - timedelta(minutes=age_min + 5),
                             fetched_at=self.clock(), status="accepted")
                s.add(n)
                s.flush()
                ids = [n.id]
            d = Decision(created_at=self.clock() - timedelta(minutes=age_min), ticker=sym, stage="decision",
                         action="buy", status="proposed", reason="score ok", score=Decimal(str(score)),
                         conviction=Decimal("0.7"), thesis="Beat and raise should drive follow-through for two sessions.",
                         invalidation="Closes below the pre-news price.", planned_holding_days=planned,
                         reference_price=Decimal(str(ref)), stop_loss_pct=Decimal(str(sl)),
                         take_profit_pct=Decimal(str(tp)), news_item_ids={"ids": ids}, mode=mode,
                         dedup_group=f"g-{sym}-{age_min}-{score}")
            s.add(d)
            s.commit()
            return d.id

    def trades(self) -> list[Trade]:
        from sqlalchemy import select

        with self.sf() as s:
            return list(s.scalars(select(Trade).order_by(Trade.id)).all())

    def decision(self, did: int) -> Decision:
        with self.sf() as s:
            return s.get(Decision, did)
