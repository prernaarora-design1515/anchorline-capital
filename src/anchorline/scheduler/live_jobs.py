"""The real jobs the worker runs (Alpaca paper, Gemini free tier, SEC/Fed/BLS/BEA, Gmail).

Each returns a small JSON-able summary that is stored on its job_runs row. Clients are built lazily
and rebuilt after an error, so a transient outage does not poison the process.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from anchorline.db.models import PortfolioSnapshot, Trade
from anchorline.execution.broker import ET, AlpacaBroker, SessionDay, calendar_window
from anchorline.timeutil import utcnow


class LiveJobs:
    def __init__(self, sf: sessionmaker, settings):
        self.sf, self.s = sf, settings
        self._broker: AlpacaBroker | None = None
        self._fetcher = None

    @property
    def broker(self) -> AlpacaBroker:
        if self._broker is None:
            from anchorline.broker.alpaca import build_trading_client

            self._broker = AlpacaBroker(build_trading_client(self.s), attempts=self.s.http_retry_attempts)
        return self._broker

    @property
    def fetcher(self):
        if self._fetcher is None:
            from anchorline.news.http import Fetcher

            self._fetcher = Fetcher(user_agent=self.s.edgar_user_agent, timeout=self.s.http_timeout_seconds,
                                    attempts=self.s.http_retry_attempts)
        return self._fetcher

    def _reset_on_error(self, fn):
        try:
            return fn()
        except Exception:
            self._broker = None
            raise

    def sessions(self, start, end) -> list[SessionDay]:
        return self._reset_on_error(lambda: self.broker.sessions(start, end))

    # ------------------------------------------------------------------ jobs
    def ingest(self) -> dict:
        from anchorline.news.ingest import run_ingest

        reps = run_ingest(self.sf, self.s)
        # One source failing is normal (it is isolated and retried); the job itself still succeeded.
        return {"sources": {r.key: {"status": r.status, "new": r.new, "error": (r.error or "")[:200] or None}
                            for r in reps}}

    def signals(self) -> dict:
        from anchorline.ops.signals_live import run_live_signals

        rep, _, why = self._reset_on_error(lambda: run_live_signals(self.sf, self.s, broker=self.broker))
        return {"run_id": rep.run_id, "window": why, "proposals": len(rep.proposals), "counts": dict(rep.counts)}

    def execute(self) -> dict:
        from anchorline.execution.executor import ExecConfig, Executor
        from anchorline.risk.sectors import fetch_sector
        from anchorline.signals.market import AlpacaMarketData

        md = AlpacaMarketData(self.s, self.fetcher)
        cfg = ExecConfig(dry_run=self.s.dry_run, kill_switch=self.s.kill_switch,
                         trading_start_date=self.s.trading_start_date, environment=self.s.environment)
        rep = self._reset_on_error(lambda: Executor(self.sf, self.broker, cfg, quote=md.quote,
                                                    sector_lookup=lambda cik: fetch_sector(self.fetcher, cik)).cycle())
        if rep.counts.get("cycle_error"):
            raise RuntimeError("; ".join(e for e in rep.events if e.startswith("cycle error"))[:800])
        return {"dry_run": self.s.dry_run, "counts": dict(rep.counts), "events": rep.events[:40]}

    def snapshot(self) -> dict:
        """Account snapshot for the dashboard (equity, cash, positions, SPY), straight from Alpaca."""
        from anchorline.signals.market import AlpacaMarketData

        acct, positions = self._reset_on_error(lambda: (self.broker.account(), self.broker.positions()))
        spy = None
        try:  # benchmark for the equity chart; best effort
            q = AlpacaMarketData(self.s, self.fetcher).quote("SPY")
            if q.bid and q.ask:
                spy = Decimal(str(round((q.bid + q.ask) / 2, 4)))
        except Exception:  # noqa: BLE001
            spy = None
        with self.sf() as s:
            s.add(PortfolioSnapshot(taken_at=utcnow(), kind="intraday", equity=Decimal(str(acct.equity)),
                                    cash=Decimal(str(acct.cash)),
                                    long_market_value=Decimal(str(sum(p.market_value for p in positions.values()))),
                                    spy_price=spy,
                                    positions={k: {"qty": str(v.qty), "mv": v.market_value} for k, v in positions.items()}))
            s.commit()
        return {"equity": acct.equity, "cash": acct.cash, "positions": len(positions)}

    def inbox(self) -> dict:
        from anchorline.email.inbox import sync_inbox

        r = sync_inbox(self.sf, self.s)
        out = {"listed": r.listed, "new": r.new, "authenticated": r.authenticated, "errors": r.errors[:10]}
        # M6: act on what was stored (authenticated squad mail only), then deliver replies once.
        from anchorline.instructions.process import process_inbox

        guard, llm = self._llm()
        p = process_inbox(self.sf, self.s, guard=guard, llm=llm)
        out["instructions"] = {"seen": p.seen, "changes": p.changes, "questions": p.questions,
                               "not_authorised": p.not_authorised, "stale": p.stale, "deferred": p.deferred,
                               "replies": p.replies, "events": p.events[:10]}
        return out

    def _llm(self):
        if getattr(self.s, "gemini_api_key", None):
            from anchorline.signals.llm import GeminiClient
            from anchorline.signals.quota import QuotaGuard

            return QuotaGuard(self.sf, self.s), GeminiClient(self.s.gemini_api_key.get_secret_value())
        return None, None

    def after_close(self, sd: SessionDay) -> dict:
        out = after_close_summary(self.sf, self.broker, sd, max_per_day=None)
        out["learning"] = self.learn()
        return out

    def learn(self) -> dict:
        """M7: update source trust from trades closed so far (idempotent), with SPY over the same period."""
        from anchorline.learning.trust import update_trust
        from anchorline.signals.market import AlpacaMarketData

        md = AlpacaMarketData(self.s, self.fetcher)
        now = utcnow()

        def spy(a, b):
            pa, _, _ = md._bar_at("SPY", a, now)
            pb, _, _ = md._bar_at("SPY", b, now)
            return (pb / pa - 1) if pa and pb else None

        r = update_trust(self.sf, spy_return=spy, now=now)
        return {"trades": r.trades, "updates": r.updates, "skipped": dict(r.skipped), "changes": r.changes[:10]}

    # ------------------------------------------------------------------ M5 reports
    def _final_day(self):
        from anchorline.risk.policy import current

        with self.sf() as s:
            return current(s)[0].final_day

    def due_reports(self, now, cal) -> list:
        from datetime import time as dtime

        from anchorline.report.send import is_sent, report_key
        from anchorline.scheduler.plan import due_reports

        hh, mm = (int(x) for x in self.s.report_time_et.split(":"))
        with self.sf() as s:
            from anchorline.risk.policy import current

            pol_time = current(s)[0].report_time_et  # the squad may move it by email (M6)
        due = due_reports(now, cal, final_day=self._final_day(), report_time=pol_time or dtime(hh, mm))
        return [(k, d) for k, d in due if not is_sent(self.sf, report_key(k, d))]

    def report(self, kind: str, d) -> dict:
        from anchorline.report.send import send_report

        guard, llm = self._llm()
        try:
            broker = self.broker
        except Exception:  # noqa: BLE001 - report still goes out from the last snapshot
            broker = None
        r = send_report(self.sf, self.s, kind=kind, report_date=d, now=utcnow(), broker=broker, guard=guard, llm=llm,
                        final_day=self._final_day())
        return {"key": r.key, "status": r.status, "attempts": r.attempts, "summary": r.summary_source,
                "recipients": r.to_count}


def after_close_summary(sf: sessionmaker, broker, sd: SessionDay, *, max_per_day: int | None) -> dict:
    """Close snapshot + the day's outcomes + pacing. Idempotent per session date (job_runs key)."""
    from anchorline.risk.policy import current
    from anchorline.scheduler.pacing import pace

    acct, positions = broker.account(), broker.positions()
    start = datetime.combine(sd.date, datetime.min.time(), ET)
    with sf() as s:
        pol, _ = current(s)
        s.add(PortfolioSnapshot(taken_at=utcnow(), kind="close", equity=Decimal(str(acct.equity)),
                                cash=Decimal(str(acct.cash)),
                                long_market_value=Decimal(str(sum(p.market_value for p in positions.values()))),
                                positions={k: {"qty": str(v.qty), "mv": v.market_value} for k, v in positions.items()}))
        closed = s.scalars(select(Trade).where(Trade.status == "closed", Trade.dry_run.is_(False),
                                               Trade.exited_at >= start, Trade.exited_at < start + timedelta(days=1))).all()
        opened = s.scalar(select(func.count()).select_from(Trade).where(Trade.entered_at >= start,
                                                                        Trade.entered_at < start + timedelta(days=1))) or 0
        cal = broker.sessions(*calendar_window(sd.date))
        p = pace(s, cal, sd.date, pol.final_day, max_per_day=max_per_day or pol.max_new_buys_per_day, today_open=False)
        s.commit()
    return {"session": sd.date.isoformat(), "equity": acct.equity, "cash": acct.cash, "positions": len(positions),
            "entered_today": opened, "closed_today": len(closed),
            "realized_pnl_today": float(sum((t.realized_pnl or 0) for t in closed)),
            "exit_reasons": {r: sum(1 for t in closed if t.exit_reason == r) for r in {t.exit_reason for t in closed}},
            "pacing": p}
