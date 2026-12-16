"""Live wiring of the M2 funnel (Gemini + Alpaca), shared by `anchorline signals` and the M4 scheduler.

Kept outside `signals/` on purpose: that package must contain no order-capable code (tested).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import sessionmaker

from anchorline.execution.broker import ET, AlpacaBroker, calendar_window, session_for
from anchorline.signals.pipeline import RunReport, SignalParams, run_signals
from anchorline.signals.quota import QuotaGuard
from anchorline.signals.rules import window_reason
from anchorline.timeutil import utcnow


def run_live_signals(sf: sessionmaker, s, *, replay_hours: float = 0, now: datetime | None = None,
                     broker: AlpacaBroker | None = None) -> tuple[RunReport, QuotaGuard, str | None]:
    from anchorline.broker.alpaca import build_trading_client
    from anchorline.news.http import Fetcher
    from anchorline.risk.policy import current
    from anchorline.signals.llm import GeminiClient
    from anchorline.signals.market import AlpacaMarketData

    now = now or utcnow()
    b = broker or AlpacaBroker(build_trading_client(s), attempts=s.http_retry_attempts)
    holdings = set(b.positions())
    open_buys = {o.symbol for o in b.open_orders() if o.side == "buy"}
    today_et = now.astimezone(ET).date()
    sessions = b.sessions(*calendar_window(today_et))
    today = session_for(sessions, today_et)
    prev = [x for x in sessions if x.date < today_et]
    with sf() as db:
        pol, _ = current(db, now=now)
    why = window_reason(now, today.open if today else None, today.close if today else None,
                        trading_start_date=s.trading_start_date, environment=s.environment, kill_switch=s.kill_switch,
                        final_day=pol.final_day, final_day_cutoff_et=pol.final_day_entry_cutoff_et)
    mode = "replay" if replay_hours else "live"
    params = SignalParams(lookback_hours=replay_hours or 24, freshness_hours=replay_hours or 4)
    fetcher = Fetcher(user_agent=s.edgar_user_agent, timeout=s.http_timeout_seconds, attempts=s.http_retry_attempts)
    guard = QuotaGuard(sf, s)
    rep = run_signals(sf, s, GeminiClient(s.gemini_api_key.get_secret_value()), AlpacaMarketData(s, fetcher),
                      now=now, mode=mode, params=params, holdings=holdings, open_orders=open_buys,
                      window_reason=why, prev_close=prev[-1].close if prev else None, guard=guard,
                      real_clock=mode == "live")
    return rep, guard, why
