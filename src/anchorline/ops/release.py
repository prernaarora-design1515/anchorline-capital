"""M10 release helpers: reset test data before the window, check the release settings, and show the
next scheduled phases in IST/ET. Nothing here places orders or sends mail.

Reset keeps: sources (trust_score reset to trust_prior), news_items, news_item_tickers, instruments,
source_fetch_runs, emails_in (inbound audit trail; also stops old mail being imported again).
Reset deletes: everything the pilot itself produced while testing (decisions, trades, orders, policy
versions after v1, snapshots, job runs, LLM usage, reports and sent mail, alerts, leases, heartbeats).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from anchorline.config import AUTHORISED_SENDER, PAPER_BASE_URL
from anchorline.db import models as m
from anchorline.timeutil import ensure_utc, utcnow

# Deletion order respects foreign keys.
RESET_TABLES = [m.TrustUpdate, m.PilotAction, m.Order, m.LlmUsage, m.Trade, m.Decision, m.SignalRun, m.Report,
                m.EmailOut, m.PolicyVersion, m.Alert, m.Lease, m.PortfolioSnapshot, m.JobRun, m.Heartbeat]
KEPT_TABLES = [m.Source, m.NewsItem, m.NewsItemTicker, m.Instrument, m.SourceFetchRun, m.EmailIn]
WORKER_QUIET = timedelta(minutes=10)


class ResetRefused(RuntimeError):
    pass


def reset_counts(s: Session) -> dict[str, int]:
    return {t.__tablename__: s.scalar(select(func.count()).select_from(t)) or 0 for t in RESET_TABLES}


def reset_test_data(sf: sessionmaker, *, apply: bool, now: datetime | None = None,
                    trading_start: date = date(2026, 12, 14)) -> dict[str, Any]:
    """Plan (apply=False) or perform the pre-window reset in ONE transaction."""
    now = now or utcnow()
    with sf() as s:
        counts = reset_counts(s)
        drift = [(x.key, float(x.trust_score), float(x.trust_prior)) for x in s.scalars(select(m.Source))
                 if x.trust_score != x.trust_prior]
        out = {"would_delete" if not apply else "deleted": counts, "trust_reset": drift, "applied": False}
        if not apply:
            return out
        from zoneinfo import ZoneInfo

        if now.astimezone(ZoneInfo("America/New_York")).date() >= trading_start:
            raise ResetRefused("refusing to reset on or after the first trading day: this would erase the pilot record")
        hb = s.get(m.Heartbeat, "worker")
        if hb is not None and now - ensure_utc(hb.last_beat_at) < WORKER_QUIET:
            raise ResetRefused("the worker is running (heartbeat < 10 min old); stop it first")
        s.execute(update(m.Order).values(parent_id=None))
        for t in RESET_TABLES:
            s.execute(delete(t))
        s.execute(update(m.Source).values(trust_score=m.Source.trust_prior))
        s.commit()
        from anchorline.risk.policy import current

        current(s, now=now)  # re-seed policy version 1 (defaults)
        out["applied"] = True
        return out


@dataclass
class Check:
    name: str
    ok: bool
    detail: str


def release_checks(settings: Any, *, today: date, acct: dict | None = None, positions: int | None = None,
                   open_orders: int | None = None, grading: bool = True,
                   shorting_enabled: bool | None = None) -> list[Check]:
    """Static checks on the production settings, plus the account state when Alpaca was readable."""
    c: list[Check] = []
    c.append(Check("paper endpoint", str(settings.alpaca_base_url).rstrip("/") == PAPER_BASE_URL,
                   "trading base URL is the paper URL"))
    c.append(Check("trading start date", settings.trading_start_date == date(2026, 12, 14),
                   f"TRADING_START_DATE = {settings.trading_start_date}"))
    c.append(Check("no trading before 14 Dec", today >= date(2026, 12, 14) or settings.trading_start_date >= date(2026, 12, 14),
                   "entries are refused before the start date (executor + risk window)"))
    c.append(Check("dry run off for the window", not settings.dry_run,
                   f"DRY_RUN = {settings.dry_run} (must be false before 14 Dec 09:30 ET)"))
    c.append(Check("kill switch off", not settings.kill_switch, f"KILL_SWITCH = {settings.kill_switch}"))
    rec = [r.lower() for r in settings.report_recipients]
    own = (getattr(settings, "mail_address", "") or "").strip().lower()
    extra = [r for r in rec if r.lower() != AUTHORISED_SENDER and r.lower() != own]
    c.append(Check("report goes to the squad",
                   (AUTHORISED_SENDER in [r.lower() for r in rec] and not extra) if grading else bool(rec),
                   f"{len(rec)} recipient(s); squad address {'present' if AUTHORISED_SENDER in rec else 'missing'}"))
    c.append(Check("system mailbox set", bool(settings.mail_address), "MAIL_ADDRESS is set (not shown)"))
    c.append(Check("environment is production", settings.environment == "production",
                   f"ENVIRONMENT = {settings.environment}"))
    if acct is not None:
        c.append(Check("account equity $100,000", abs(float(acct["equity"]) - 100_000) < 0.01,
                       f"equity {float(acct['equity']):,.2f}"))
        c.append(Check("account cash $100,000", abs(float(acct["cash"]) - 100_000) < 0.01, f"cash {float(acct['cash']):,.2f}"))
    if positions is not None:
        c.append(Check("zero positions", positions == 0, f"{positions} open position(s)"))
    if acct is not None:
        # The risk engine rejects every entry while shorting is possible (rule 6), so a skipped
        # `configure-account --apply` would silently mean zero trades.
        c.append(Check("shorting disabled on the account", shorting_enabled is False,
                       f"shorting_enabled = {shorting_enabled}; fix with configure-account --apply"))
    if open_orders is not None:
        c.append(Check("zero open orders", open_orders == 0, f"{open_orders} open order(s)"))
    return c


def upcoming_phases(sessions, now: datetime, n_days: int = 2) -> list[tuple[str, datetime]]:
    """Phase start times for the next `n_days` sessions (from the broker calendar), soonest first."""
    from anchorline.scheduler import plan

    out = []
    for d in sessions:
        if d.close + plan.AFTER_CLOSE < now:
            continue
        from zoneinfo import ZoneInfo

        et = ZoneInfo("America/New_York")
        pre = datetime.combine(d.date, plan.PREMARKET_START, et)
        for name, t in [("premarket", pre), ("opening_wait", d.open), ("session", d.open + plan.OPEN_WAIT),
                        ("closing", d.close - plan.CLOSE_MARGIN), ("after_close", d.close),
                        ("overnight", d.close + plan.AFTER_CLOSE)]:
            if t >= now:
                out.append((name, t))
        n_days -= 1
        if n_days == 0:
            break
    return sorted(out, key=lambda x: x[1])
