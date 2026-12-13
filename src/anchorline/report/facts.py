"""Collect every figure for a report from the database and the broker. No LLM is involved here.

The result is a plain JSON-able dict that is frozen in `reports.facts`, so a retried send uses the
same numbers, and the email can always be traced back to rows (trade ids, decision ids, sources).
Money is rounded to cents only when rendered; here values are kept as floats from Decimal columns.
"""

from __future__ import annotations

from collections import Counter
from datetime import timedelta, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from anchorline.db.models import (
    Alert,
    Decision,
    EmailOut,
    JobRun,
    LlmUsage,
    NewsItem,
    PolicyVersion,
    PortfolioSnapshot,
    Report,
    SignalRun,
    Source,
    Trade,
)
from anchorline.execution.broker import ET
from anchorline.risk.policy import Policy, current
from anchorline.timeutil import ensure_utc

OPEN_STATES = ("open", "trimming", "exiting")
TARGET_COMPLETED = 20


def _f(v: Any) -> float | None:
    return None if v is None else float(v)


def _iso(v: datetime | None) -> str | None:
    return None if v is None else ensure_utc(v).isoformat()


def _reason_code(reason: str | None) -> str:
    """'below_threshold: score 0.41 < 0.55 | risk: x' -> 'below_threshold' (stable category for counts)."""
    r = (reason or "unknown").strip()
    if "| risk:" in r:
        return "risk_rejected"
    return r.split(":", 1)[0].strip()[:60] or "unknown"


def _trade_row(t: Trade) -> dict:
    return {"trade_id": t.id, "decision_id": t.decision_id, "ticker": t.ticker, "status": t.status,
            "headline": t.headline, "source": t.source_name, "url": t.news_url,
            "published_at": _iso(t.news_published_at), "thesis": t.thesis,
            "entry_qty": _f(t.entry_qty), "entry_price": _f(t.entry_avg_price), "entered_at": _iso(t.entered_at),
            "exit_qty": _f(t.exit_qty), "exit_price": _f(t.exit_avg_price), "exited_at": _iso(t.exited_at),
            "exit_reason": t.exit_reason, "realized_pnl": _f(t.realized_pnl),
            # trades.return_pct is stored as a fraction (0.0179 = 1.79%); reports show percent
            "return_pct": None if t.return_pct is None else float(t.return_pct) * 100,
            "planned_exit_date": t.planned_exit_date.isoformat() if t.planned_exit_date else None,
            "exit_deadline": t.exit_deadline_session.isoformat() if t.exit_deadline_session else None,
            "stop_price": _f(t.stop_price), "take_profit_price": _f(t.take_profit_price),
            "current_qty": _f(t.current_qty)}


def window_start_for(s: Session, kind: str, fallback: datetime) -> tuple[datetime, str | None]:
    """A report covers everything since the end of the last report that was actually SENT."""
    q = (select(Report).join(EmailOut, EmailOut.id == Report.email_out_id)
         .where(EmailOut.status == "sent").order_by(Report.window_end.desc()).limit(1))
    last = s.scalars(q).first()
    if last is None:
        return fallback, None
    return ensure_utc(last.window_end), last.report_key


def collect(s: Session, *, kind: str, report_date: date, window_start: datetime, window_end: datetime,
            broker=None, starting_equity: float = 100_000.0, previous_key: str | None = None,
            final_day: date | None = None) -> dict:
    ws, we = ensure_utc(window_start), ensure_utc(window_end)
    f: dict[str, Any] = {"kind": kind, "report_date": report_date.isoformat(), "window_start": ws.isoformat(),
                         "window_end": we.isoformat(), "previous_report": previous_key, "problems": []}

    # ---------------------------------------------------------------- account (broker first, else snapshot)
    acct, positions, src = None, {}, None
    if broker is not None:
        try:
            a, pos = broker.account(), broker.positions()
            acct = {"equity": float(a.equity), "cash": float(a.cash), "last_equity": float(a.last_equity)}
            positions = {k: {"qty": float(v.qty), "market_value": float(v.market_value),
                             "avg_entry_price": float(v.avg_entry_price), "current_price": float(v.current_price)}
                         for k, v in pos.items()}
            src = "broker"
        except Exception as e:  # noqa: BLE001 - report still goes out, from the last snapshot
            f["problems"].append({"what": "broker", "detail": f"account/positions unavailable: {type(e).__name__}: {str(e)[:160]}"})
    if acct is None:
        snap = s.scalars(select(PortfolioSnapshot).order_by(PortfolioSnapshot.taken_at.desc()).limit(1)).first()
        if snap is not None:
            acct = {"equity": float(snap.equity), "cash": float(snap.cash), "last_equity": None}
            positions = {k: {"qty": float(v.get("qty", 0)), "market_value": float(v.get("mv", 0) or 0),
                             "avg_entry_price": None, "current_price": None} for k, v in (snap.positions or {}).items()}
            src = f"snapshot {ensure_utc(snap.taken_at).isoformat()}"
    if acct is not None:
        eq = acct["equity"]
        acct.update({"source": src, "starting_equity": starting_equity,
                     "return_pct": (eq / starting_equity - 1) * 100,
                     "cash_pct": (acct["cash"] / eq * 100) if eq else None,
                     "positions_value": sum(p["market_value"] for p in positions.values())})
    f["account"] = acct
    if acct is None:
        f["problems"].append({"what": "account", "detail": "no broker connection and no portfolio snapshot yet"})

    # ---------------------------------------------------------------- trades
    live = Trade.dry_run.is_(False)
    bought = s.scalars(select(Trade).where(live, Trade.entered_at >= ws, Trade.entered_at < we)
                       .order_by(Trade.entered_at)).all()
    sold = s.scalars(select(Trade).where(live, Trade.status == "closed", Trade.exited_at >= ws, Trade.exited_at < we)
                     .order_by(Trade.exited_at)).all()
    open_ = s.scalars(select(Trade).where(live, Trade.status.in_(OPEN_STATES)).order_by(Trade.planned_exit_date)).all()
    f["bought"] = [_trade_row(t) for t in bought]
    f["sold"] = [_trade_row(t) for t in sold]
    f["open"] = []
    for t in open_:
        row = _trade_row(t)
        p = positions.get(t.ticker) or {}
        row["current_price"] = p.get("current_price")
        row["market_value"] = p.get("market_value")
        if p.get("current_price") and t.entry_avg_price:
            qty = float(t.current_qty or t.entry_qty or 0)
            row["unrealized_pnl"] = (p["current_price"] - float(t.entry_avg_price)) * qty
            row["unrealized_pct"] = (p["current_price"] / float(t.entry_avg_price) - 1) * 100
        f["open"].append(row)
    unexplained = sorted(set(positions) - {t.ticker for t in open_})
    if unexplained:
        f["problems"].append({"what": "positions", "detail": f"broker positions with no open trade: {', '.join(unexplained)}"})

    closed_all = s.scalars(select(Trade).where(live, Trade.status == "closed")).all()
    rets = [float(t.return_pct) * 100 for t in closed_all if t.return_pct is not None]  # fraction -> percent
    f["track_record"] = {
        "completed": len(closed_all), "target": TARGET_COMPLETED,
        "wins": sum(1 for t in closed_all if (t.realized_pnl or 0) > 0),
        "losses": sum(1 for t in closed_all if (t.realized_pnl or 0) < 0),
        "realized_pnl": float(sum((t.realized_pnl or Decimal(0)) for t in closed_all)),
        "avg_return_pct": (sum(rets) / len(rets)) if rets else None,
        "exit_reasons": dict(Counter(t.exit_reason or "unknown" for t in closed_all)),
        "open_now": len(open_),
    }

    # ---------------------------------------------------------------- decisions and skip reasons (the "why")
    decs = s.scalars(select(Decision).where(Decision.created_at >= ws, Decision.created_at < we)).all()
    skipped = [d for d in decs if d.status in ("skipped", "rejected")]
    reasons = Counter(_reason_code(d.reason) for d in skipped)
    examples = []
    for code, _n in reasons.most_common(4):
        d = next(d for d in skipped if _reason_code(d.reason) == code)
        examples.append({"code": code, "ticker": d.ticker, "decision_id": d.id, "reason": (d.reason or "")[:200]})
    f["decisions"] = {"total": len(decs), "proposed": sum(1 for d in decs if d.action == "buy"),
                      "skipped_or_rejected": len(skipped), "by_reason": dict(reasons.most_common()),
                      "examples": examples}
    # Scheduler activity: did the signal and execute jobs run, and if they skipped, why (stored reasons).
    runs = s.scalars(select(JobRun).where(JobRun.started_at >= ws, JobRun.started_at < we,
                                          JobRun.job_name.in_(("signals", "execute")))).all()
    skip_reasons = Counter(f"{j.job_name}: {(j.details or {}).get('reason', 'skipped')[:100]}"
                           for j in runs if j.status == "skipped")
    deferred: Counter = Counter()
    for j in runs:
        for k, v in ((j.details or {}).get("counts") or {}).items():
            if k.startswith("deferred:") or k in ("kill_switch", "entries_disabled", "risk_rejected"):
                deferred[k] += int(v or 0)
    sig_runs = s.scalars(select(SignalRun).where(SignalRun.started_at >= ws, SignalRun.started_at < we)).all()
    f["activity"] = {"signal_job_runs": sum(1 for j in runs if j.job_name == "signals"),
                     "execute_job_runs": sum(1 for j in runs if j.job_name == "execute"),
                     "signal_runs": len(sig_runs), "signal_runs_failed": sum(1 for r in sig_runs if r.ok is False),
                     "skipped_jobs": dict(skip_reasons.most_common(5)), "execute_counts": dict(deferred.most_common(6))}
    f["news"] = {"items_in_window": s.scalar(select(func.count()).select_from(NewsItem)
                                             .where(NewsItem.fetched_at >= ws, NewsItem.fetched_at < we)) or 0}

    # ---------------------------------------------------------------- sources and trust (change vs last report)
    prev_trust = {}
    if previous_key:
        prev = s.scalar(select(Report).where(Report.report_key == previous_key))
        prev_trust = {x["key"]: x["trust"] for x in ((prev.facts or {}).get("sources") or [])} if prev else {}
    f["sources"] = []
    for src_row in s.scalars(select(Source).order_by(Source.key)).all():
        trust = float(src_row.trust_score)
        before = prev_trust.get(src_row.key)
        f["sources"].append({"key": src_row.key, "name": src_row.name, "trust": trust,
                             "prior": float(src_row.trust_prior), "change": (trust - before) if before is not None else None,
                             "reason": src_row.trust_reason, "failing": int(src_row.consecutive_failures or 0),
                             "last_error": (src_row.last_error or "")[:160] or None})
        if (src_row.consecutive_failures or 0) >= 3:
            f["problems"].append({"what": f"source {src_row.key}",
                                  "detail": f"{src_row.consecutive_failures} failed fetches in a row: {(src_row.last_error or '')[:120]}"})

    # ---------------------------------------------------------------- policy in force
    pol, pol_id = current(s, now=we)
    row = s.get(PolicyVersion, pol_id)
    defaults = Policy().model_dump(mode="json")
    now_params = pol.model_dump(mode="json")
    changed_from_default = {k: {"default": defaults[k], "now": v} for k, v in now_params.items() if defaults.get(k) != v}
    new_versions = s.scalars(select(PolicyVersion).where(PolicyVersion.created_at >= ws, PolicyVersion.created_at < we)
                             .order_by(PolicyVersion.version)).all()
    f["policy"] = {"version": row.version if row else None, "origin": row.origin if row else None,
                   "effective_from": _iso(row.effective_from) if row else None,
                   "changed_from_default": changed_from_default,
                   "new_in_window": [{"version": v.version, "origin": v.origin, "note": v.note, "diff": v.diff}
                                     for v in new_versions],
                   "entries_enabled": pol.entries_enabled, "final_day": pol.final_day.isoformat()}

    # ---------------------------------------------------------------- running cost (free tier: actual spend 0)
    def usage(since: datetime | None) -> dict:
        q = select(func.count(), func.coalesce(func.sum(LlmUsage.cost_usd), 0),
                   func.coalesce(func.sum(LlmUsage.input_tokens + LlmUsage.output_tokens + LlmUsage.thoughts_tokens), 0))
        if since is not None:
            q = q.where(LlmUsage.created_at >= since, LlmUsage.created_at < we)
        n, cost, tok = s.execute(q).one()
        return {"calls": int(n), "tokens": int(tok), "paid_tier_equivalent_usd": float(cost)}
    qrows = s.execute(select(LlmUsage.error).where(LlmUsage.created_at >= ws, LlmUsage.created_at < we,
                                                   LlmUsage.error.is_not(None))).scalars().all()
    qblocks: dict[str, int] = {}
    for err in qrows:
        k = (err or "").split(":", 1)[0]
        if k in ("daily_quota", "rate_limited", "blocked_by_guard", "billing_or_tier"):
            qblocks[k] = qblocks.get(k, 0) + 1
    quota_hit = any(qblocks.get(k) for k in ("daily_quota", "blocked_by_guard", "billing_or_tier"))
    f["quota"] = {"blocks": qblocks, "entries_paused": quota_hit}
    if quota_hit:
        f["problems"].append({"what": "Gemini free-tier limit",
                              "detail": "reached in this period (" + ", ".join(f"{k} {v}" for k, v in qblocks.items())
                                        + "): new entries were paused until the quota reset; exits and stops kept working"})
    f["cost"] = {"window": usage(ws), "total": usage(None), "actual_spend_usd": 0.0,
                 "note": "Gemini free tier, no billing: actual spend is $0; the equivalent is what paid tier would cost."}

    # ---------------------------------------------------------------- worker uptime (staleness alert)
    f["uptime"] = None
    try:
        from anchorline.db.models import Tick
        from anchorline.scheduler.uptime import STALE_IN_MARKET, market_gaps

        rows = s.execute(select(Tick.started_at, Tick.runner).where(Tick.standby.is_(False),
                                                                    Tick.started_at >= ws - timedelta(hours=6),
                                                                    Tick.started_at < we)).all()
        times = [ensure_utc(t) for t, _ in rows]
        runners: dict[str, int] = {}
        for t, r in rows:
            if ensure_utc(t) >= ws:
                runners[r] = runners.get(r, 0) + 1
        sessions = []
        if broker is not None:
            try:
                sessions = [(x.open, x.close) for x in broker.sessions(ws.date() - timedelta(days=1), we.date())]
            except Exception:  # noqa: BLE001 - no calendar: report ticks without the market-hours check
                sessions = []
        gaps = market_gaps(times, sessions, ws, we) if sessions else []
        f["uptime"] = {"ticks": sum(runners.values()), "runners": runners, "gaps": gaps,
                       "market_hours_checked": bool(sessions), "threshold_min": int(STALE_IN_MARKET.total_seconds() // 60)}
        for g in gaps:
            f["problems"].append({"what": "worker stale during market hours",
                                  "detail": f"no tick for {g['minutes']} min from {g['from'][:16]}Z to {g['to'][:16]}Z"
                                            "; protective stops stayed at the broker"})
    except Exception as e:  # noqa: BLE001 - the report must still go out
        f["problems"].append({"what": "uptime check", "detail": type(e).__name__})

    # ---------------------------------------------------------------- failures
    bad_jobs = s.scalars(select(JobRun).where(JobRun.started_at >= ws, JobRun.started_at < we,
                                              JobRun.status.in_(("error", "gave_up")))).all()
    by_job: dict[str, dict] = {}
    for j in bad_jobs:
        e = by_job.setdefault(j.job_name, {"count": 0, "gave_up": 0, "last_error": None})
        e["count"] += 1
        e["gave_up"] += j.status == "gave_up"
        e["last_error"] = (j.error or "")[:160]
    for name, e in sorted(by_job.items()):
        f["problems"].append({"what": f"job {name}",
                              "detail": f"{e['count']} failed run(s){', ' + str(e['gave_up']) + ' gave up' if e['gave_up'] else ''}; last: {e['last_error']}"})
    for a in s.scalars(select(Alert).where(Alert.created_at >= ws, Alert.created_at < we,
                                           Alert.severity.in_(("warn", "critical")))).all():
        f["problems"].append({"what": f"alert {a.kind}" + (f" {a.ticker}" if a.ticker else ""), "detail": a.message[:200]})
    for e in s.scalars(select(EmailOut).where(EmailOut.created_at >= ws, EmailOut.created_at < we,
                                              EmailOut.status == "failed")).all():
        f["problems"].append({"what": f"email {e.kind}", "detail": (e.last_error or "send failed")[:160]})

    # ---------------------------------------------------------------- email (M6): instructions and unauthorised mail
    from anchorline.db.models import EmailIn
    from anchorline.email.inbox import redacted_sender

    mails = s.scalars(select(EmailIn).where(EmailIn.processed_at >= ws, EmailIn.processed_at < we)
                      .order_by(EmailIn.processed_at)).all()
    f["mail"] = {
        "instructions": [{"received_at": _iso(e.received_at), "classification": e.classification,
                          "subject": (e.subject or "")[:120], "outcome": (e.outcome or "")[:200]}
                         for e in mails if e.authenticated and e.classification != "irrelevant"],
        # Not authorised: logged and listed here, never acted on. Sender shown as stored (domain only for
        # outside senders, for privacy); subject only for mail claiming to be the squad address.
        "not_authorised": [{"received_at": _iso(e.received_at), "sender": redacted_sender(e.from_addr or "")
                            if "@" in (e.from_addr or "") and not (e.from_addr or "").startswith("*@") else e.from_addr,
                            "subject": (e.subject or "")[:120] if e.subject else None, "why": (e.outcome or "")[:120]}
                           for e in mails if e.classification in ("not_authorised", "stale")],
    }
    f["report_sections"] = list(pol.report_sections)
    from anchorline.learning.trust import outcomes_by_event

    f["by_event"] = outcomes_by_event(s)  # shown only; never used to tune limits (M7)

    # ---------------------------------------------------------------- what happens next
    f["final_day"] = (final_day or pol.final_day).isoformat()
    f["is_final_day"] = report_date >= (final_day or pol.final_day)
    return f


def number_tokens(facts: dict) -> set[str]:
    """Every number that appears in the facts, in the forms a sentence might use (for the LLM check)."""
    out: set[str] = set()

    def add(x: float) -> None:
        for v in (x, abs(x)):
            out.update({f"{v:.0f}", f"{v:.1f}", f"{v:.2f}", f"{v:,.0f}", f"{v:,.2f}"})
            if float(v).is_integer():
                out.add(str(int(v)))

    def walk(o: Any) -> None:
        if isinstance(o, bool) or o is None:
            return
        if isinstance(o, (int, float)):
            add(float(o))
        elif isinstance(o, dict):
            for v in o.values():
                walk(v)
            add(float(len(o)))
        elif isinstance(o, list):
            for v in o:
                walk(v)
            add(float(len(o)))
        elif isinstance(o, str):
            import re

            for m in re.findall(r"\d[\d,]*\.?\d*", o):
                out.add(m.rstrip(".,"))
    walk(facts)
    return out


def et_date(dt: datetime) -> date:
    return ensure_utc(dt).astimezone(ET).date()
