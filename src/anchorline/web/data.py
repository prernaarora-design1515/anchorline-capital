"""Read-only queries for the dashboard. Everything comes from the shared database (the worker writes it),
so the pages still show the last stored data when Alpaca is down.

Privacy: no keys, account ids or email addresses ever leave this module. Senders are shown as
"squad (verified)" or "outside sender"; costs appear only in the operator view.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from anchorline.db.models import (Decision, EmailIn, EmailOut, Heartbeat, JobRun, LlmUsage, NewsItem, PolicyVersion,
                                  PortfolioSnapshot, Source, Trade, TrustUpdate)
from anchorline.timeutil import ensure_utc, utcnow

ET_TZ = "America/New_York"
HEARTBEAT_STALE = timedelta(minutes=5)  # legacy name; liveness() below decides
# The worker runs as a GitHub Actions loop (a tick every 2 min in market phases, every 15 min overnight; PC as standby).
STALE_IN_MARKET = timedelta(minutes=15)   # staleness alert: no tick for 15 min while the US market is open
STALE_OFF_HOURS = timedelta(minutes=60)  # overnight ticks are every 30 min
ACTIVE = ("pending_entry", "open", "exiting", "trimming")


def _f(x) -> float | None:
    return None if x is None else float(x)


def _iso(dt) -> str | None:
    return ensure_utc(dt).isoformat() if dt else None


def snapshots(s: Session, limit: int = 2000) -> list[PortfolioSnapshot]:
    rows = s.scalars(select(PortfolioSnapshot).order_by(desc(PortfolioSnapshot.taken_at)).limit(limit)).all()
    return list(reversed(rows))


def account(s: Session, starting_equity: float) -> dict[str, Any]:
    snaps = s.scalars(select(PortfolioSnapshot).order_by(desc(PortfolioSnapshot.taken_at)).limit(1)).all()
    last = snaps[0] if snaps else None
    if last is None:
        return {"available": False, "starting_equity": starting_equity}
    eq = float(last.equity)
    # "Today's change": versus the last close snapshot before today's (ET) date, else the first snapshot.
    from zoneinfo import ZoneInfo

    et = ZoneInfo(ET_TZ)
    today = ensure_utc(last.taken_at).astimezone(et).date()
    start_today = datetime.combine(today, datetime.min.time(), et)
    prev = s.scalars(select(PortfolioSnapshot).where(PortfolioSnapshot.taken_at < start_today)
                     .order_by(desc(PortfolioSnapshot.taken_at)).limit(1)).first()
    base = float(prev.equity) if prev is not None else starting_equity
    return {"available": True, "equity": eq, "cash": float(last.cash),
            "invested": _f(last.long_market_value) or 0.0, "as_of": _iso(last.taken_at),
            "starting_equity": starting_equity, "return_abs": eq - starting_equity,
            "return_pct": (eq / starting_equity - 1) if starting_equity else None,
            "today_abs": eq - base, "today_pct": (eq / base - 1) if base else None,
            "positions": {k: {"qty": float(v.get("qty") or 0), "mv": float(v.get("mv") or 0)}
                          for k, v in (last.positions or {}).items()}}


def curve(s: Session, starting_equity: float, max_points: int = 240) -> dict[str, Any]:
    """Portfolio return and SPY return (both from the first snapshot), downsampled for a small SVG."""
    snaps = snapshots(s)
    if not snaps:
        return {"points": [], "has_spy": False}
    step = max(1, len(snaps) // max_points)
    pts = snaps[::step]
    if pts[-1] is not snaps[-1]:
        pts.append(snaps[-1])
    spy0 = next((float(x.spy_price) for x in snaps if x.spy_price), None)
    out = []
    for x in pts:
        out.append({"t": _iso(x.taken_at), "eq": float(x.equity), "port": float(x.equity) / starting_equity - 1,
                    "spy": (float(x.spy_price) / spy0 - 1) if spy0 and x.spy_price else None})
    return {"points": out, "has_spy": spy0 is not None}


def curve_summary(c: dict[str, Any]) -> dict[str, Any] | None:
    """Plain-language numbers for the chart header: fund return, SPY return, the gap."""
    pts = c["points"]
    if not pts:
        return None
    last = pts[-1]
    spy = next((p["spy"] for p in reversed(pts) if p["spy"] is not None), None)
    return {"port": last["port"], "eq": last.get("eq"), "spy": spy,
            "gap": (last["port"] - spy) if spy is not None else None,
            "hi": max(p["port"] for p in pts), "lo": min(p["port"] for p in pts)}


def svg_curve(c: dict[str, Any], w: int = 640, h: int = 220) -> str:
    """Inline SVG with a hover layer: each point's time, equity and returns ride in a data attribute."""
    import json
    from datetime import datetime

    pts = c["points"]
    if len(pts) < 2:
        return ""
    vals = [p["port"] for p in pts] + [p["spy"] for p in pts if p["spy"] is not None] + [0.0]
    lo, hi = min(vals), max(vals)
    if hi - lo < 0.002:
        lo, hi = lo - 0.001, hi + 0.001
    padl, padr, top, bot = 46, 10, 10, 30

    def X(i):
        return padl + (w - padl - padr) * i / (len(pts) - 1)

    def Y(v):
        return top + (h - top - bot) * (hi - v) / (hi - lo)

    port = " ".join(f"{X(i):.1f},{Y(p['port']):.1f}" for i, p in enumerate(pts))
    spy = " ".join(f"{X(i):.1f},{Y(p['spy']):.1f}" for i, p in enumerate(pts) if p["spy"] is not None)
    area = f"{X(0):.1f},{Y(0):.1f} {port} {X(len(pts) - 1):.1f},{Y(0):.1f}"
    parts = [f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="Portfolio return versus SPY" class="chart">',
             '<defs><linearGradient id="cfill" x1="0" x2="0" y1="0" y2="1">'
             '<stop offset="0" stop-color="currentColor" stop-opacity=".22"/>'
             '<stop offset="1" stop-color="currentColor" stop-opacity="0"/></linearGradient></defs>']
    for k in range(5):  # horizontal grid with % labels
        v = hi - (hi - lo) * k / 4
        parts.append(f'<line x1="{padl}" x2="{w - padr}" y1="{Y(v):.1f}" y2="{Y(v):.1f}" class="grid"/>'
                     f'<text x="{padl - 6}" y="{Y(v) + 3:.1f}" class="ax" text-anchor="end">{v:+.2%}</text>')
    parts.append(f'<line x1="{padl}" x2="{w - padr}" y1="{Y(0):.1f}" y2="{Y(0):.1f}" class="zero"/>')
    seen = set()
    for i in (0, len(pts) // 3, 2 * len(pts) // 3, len(pts) - 1):  # date labels along the bottom
        try:
            d = datetime.fromisoformat(pts[i]["t"].replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            continue
        lab = f"{d.day} {d:%b}"
        if lab in seen:
            continue
        seen.add(lab)
        anchor = "start" if i == 0 else ("end" if i == len(pts) - 1 else "middle")
        parts.append(f'<text x="{X(i):.1f}" y="{h - 8}" class="ax" text-anchor="{anchor}">{lab}</text>')
    parts.append(f'<polygon points="{area}" class="area"/>')
    if spy:
        parts.append(f'<polyline points="{spy}" class="spy"/>')
    parts.append(f'<polyline points="{port}" class="port"/>')
    lx, ly = X(len(pts) - 1), Y(pts[-1]["port"])
    parts.append(f'<circle cx="{lx:.1f}" cy="{ly:.1f}" r="3.5" class="dot"/>')
    payload = [{"t": p["t"], "e": round(p["eq"], 2) if p.get("eq") is not None else None,
                "p": round(p["port"], 5), "s": None if p["spy"] is None else round(p["spy"], 5),
                "x": round(X(i), 1), "y": round(Y(p["port"]), 1),
                "y2": None if p["spy"] is None else round(Y(p["spy"]), 1)} for i, p in enumerate(pts)]
    parts.append('<g class="hov" style="display:none"><line class="hl" y1="%d" y2="%d"/>'
                 '<circle r="4.5" class="hd"/><circle r="3.5" class="hs"/></g>' % (top, h - bot))
    parts.append(f'<rect x="{padl}" y="0" width="{w - padl - padr}" height="{h}" class="hit"/>')
    parts.append("</svg>")
    from markupsafe import escape
    return (f'<div class="cwrap" data-w="{w}" data-pts="{escape(json.dumps(payload))}">'
            + "".join(parts) + '<div class="ctip" role="status" aria-live="polite"></div></div>')


def trades(s: Session, limit: int = 200) -> list[dict[str, Any]]:
    from anchorline.db.models import Order

    rows = s.scalars(select(Trade).where(Trade.dry_run.is_(False)).order_by(desc(Trade.created_at)).limit(limit)).all()
    order_ids: dict[int, list[str]] = defaultdict(list)
    if rows:
        for tid, coid in s.execute(select(Order.trade_id, Order.client_order_id)
                                   .where(Order.trade_id.in_([t.id for t in rows])).order_by(Order.id)).all():
            order_ids[tid].append(coid)
    out = []
    for t in rows:
        out.append({"id": t.id, "ticker": t.ticker, "status": t.status, "thesis": t.thesis, "headline": t.headline,
                    "source": t.source_name, "url": t.news_url, "published_at": _iso(t.news_published_at),
                    "entered_at": _iso(t.entered_at), "entry_price": _f(t.entry_avg_price), "qty": _f(t.entry_qty),
                    "exited_at": _iso(t.exited_at), "exit_price": _f(t.exit_avg_price), "exit_reason": t.exit_reason,
                    "pnl": _f(t.realized_pnl), "return_pct": _f(t.return_pct), "spy_return_pct": _f(t.spy_return_pct),
                    "planned_exit": t.planned_exit_date.isoformat() if t.planned_exit_date else None,
                    "deadline": t.exit_deadline_session.isoformat() if t.exit_deadline_session else None,
                    "stop": _f(t.stop_price), "target": _f(t.take_profit_price),
                    "orders": order_ids.get(t.id, []), "entry_order": f"al-d{t.decision_id}-entry"})
    return out


def open_positions(s: Session, acct: dict[str, Any]) -> list[dict[str, Any]]:
    live = s.scalars(select(Trade).where(Trade.status.in_(ACTIVE), Trade.dry_run.is_(False))).all()
    pos = acct.get("positions") or {}
    out = []
    for t in live:
        mv = (pos.get(t.ticker) or {}).get("mv")
        out.append({"ticker": t.ticker, "qty": _f(t.current_qty or t.entry_qty), "entry_price": _f(t.entry_avg_price),
                    "market_value": mv, "entered_at": _iso(t.entered_at), "planned_exit": t.planned_exit_date,
                    "deadline": t.exit_deadline_session, "headline": t.headline, "url": t.news_url,
                    "status": t.status})
    known = {t["ticker"] for t in out}
    for sym, p in pos.items():  # broker holds something without a trade record: show it plainly
        if sym not in known:
            out.append({"ticker": sym, "qty": p["qty"], "market_value": p["mv"], "status": "unexplained (being closed)",
                        "entry_price": None, "entered_at": None, "planned_exit": None, "deadline": None,
                        "headline": None, "url": None})
    return out


def ideas_not_taken(s: Session, limit: int = 60) -> list[dict[str, Any]]:
    rows = s.scalars(select(Decision).where(Decision.status.in_(("rejected", "skipped")), Decision.mode == "live")
                     .order_by(desc(Decision.created_at)).limit(limit)).all()
    ids = {i for d in rows for i in (d.news_item_ids or {}).get("ids", [])[:1]}
    news = {n.id: n for n in s.scalars(select(NewsItem).where(NewsItem.id.in_(ids)))} if ids else {}
    out = []
    for d in rows:
        first = (d.news_item_ids or {}).get("ids", [None])[:1]
        n = news.get(first[0]) if first else None
        out.append({"at": _iso(d.created_at), "ticker": d.ticker, "stage": d.stage, "status": d.status,
                    "score": _f(d.score), "reason": (d.reason or "")[:300], "headline": n.headline if n else None,
                    "url": n.url if n else None})
    return out


def sources(s: Session) -> list[dict[str, Any]]:
    out = []
    for src in s.scalars(select(Source).order_by(Source.key)):
        out.append({"key": src.key, "name": src.name, "prior": float(src.trust_prior), "trust": float(src.trust_score),
                    "enabled": src.enabled, "last_ok": _iso(src.last_ok_at), "last_error_at": _iso(src.last_error_at)})
    return out


def trust_changes(s: Session, limit: int = 100) -> list[dict[str, Any]]:
    q = (select(TrustUpdate, Source.name, Trade.ticker).join(Source, Source.id == TrustUpdate.source_id)
         .join(Trade, Trade.id == TrustUpdate.trade_id).order_by(desc(TrustUpdate.created_at)).limit(limit))
    return [{"at": _iso(u.created_at), "source": n, "ticker": tk, "before": float(u.trust_before),
             "after": float(u.trust_after), "excess": _f(u.excess_return), "outcome": float(u.outcome),
             "event_type": u.event_type} for u, n, tk in s.execute(q).all()]


def by_event(s: Session) -> list[dict[str, Any]]:
    from anchorline.learning.trust import outcomes_by_event

    return outcomes_by_event(s)


def policy_versions(s: Session) -> list[dict[str, Any]]:
    return [{"version": v.version, "origin": v.origin, "at": _iso(v.effective_from), "diff": v.diff or {},
             "note": (v.note or "").split(":")[0] if v.origin == "email" else (v.note or "")}
            for v in s.scalars(select(PolicyVersion).order_by(desc(PolicyVersion.version)))]


def email_log(s: Session, limit: int = 100) -> list[dict[str, Any]]:
    out = []
    for e in s.scalars(select(EmailIn).order_by(desc(EmailIn.fetched_at)).limit(limit)):
        squad = bool(e.authenticated)
        out.append({"at": _iso(e.received_at or e.fetched_at),
                    "sender": "squad (verified)" if squad else "outside sender (not authorised)",
                    "subject": ((e.subject or "(no subject)")[:120]) if squad else None,
                    "classification": e.classification or "pending", "outcome": (e.outcome or "")[:200] if squad else None})
    replies = [{"at": _iso(o.sent_at or o.created_at), "kind": o.kind, "status": o.status, "subject": o.subject[:120]}
               for o in s.scalars(select(EmailOut).order_by(desc(EmailOut.created_at)).limit(limit))]
    return out, replies


def _error_kind(err: str | None) -> str:
    """Public page: only the exception type. Messages can carry host names or email addresses."""
    kind = (err or "").split(":", 1)[0].strip()
    return kind if kind.replace("_", "").replace(".", "").isalnum() else "error"


def market_open(details: dict | None, now: datetime) -> bool | None:
    """Is the US market open now? From the sessions the worker copied out of Alpaca's calendar.
    None when unknown (no heartbeat yet)."""
    sess = (details or {}).get("sessions") or []
    if not sess:
        return None
    for o, c in sess:
        if ensure_utc(datetime.fromisoformat(o)) <= now < ensure_utc(datetime.fromisoformat(c)):
            return True
    return False


def liveness(s: Session, now: datetime | None = None) -> dict[str, Any]:
    """Heartbeat age (clamped at zero: the worker's and the reader's clocks can differ by seconds), the
    latest tick, whether the market is open, and the staleness alert."""
    from anchorline.db.models import Tick

    now = now or utcnow()
    hb = s.get(Heartbeat, "worker")
    details = (hb.details or {}) if hb else {}
    age = max(0.0, (now - ensure_utc(hb.last_beat_at)).total_seconds()) if hb else None
    try:
        t = s.scalars(select(Tick).where(Tick.standby.is_(False)).order_by(desc(Tick.started_at)).limit(1)).first()
    except Exception:  # noqa: BLE001 - table not there yet on an old database
        t = None
    tick_at = ensure_utc(t.started_at) if t else (ensure_utc(hb.last_beat_at) if hb else None)
    tick_age = max(0.0, (now - tick_at).total_seconds()) if tick_at else None
    mkt = market_open(details, now)
    limit = STALE_IN_MARKET if mkt else STALE_OFF_HOURS
    ok = tick_age is not None and tick_age <= limit.total_seconds()
    return {"heartbeat_age_s": None if age is None else int(age), "heartbeat_at": _iso(hb.last_beat_at) if hb else None,
            "last_tick_at": _iso(tick_at), "last_tick_age_s": None if tick_age is None else int(tick_age),
            "last_tick_runner": (t.runner if t else details.get("runner")), "market_open": mkt, "worker_ok": ok,
            "stale_alert": bool(mkt) and not ok,
            "stale_minutes": None if tick_age is None else int(tick_age // 60), "details": details}


def health(s: Session, now: datetime | None = None) -> dict[str, Any]:
    now = now or utcnow()
    lv = liveness(s, now)
    hb_details = lv["details"]
    since = now - timedelta(hours=24)
    jobs = s.execute(select(JobRun.job_name, JobRun.status, func.count()).where(JobRun.started_at >= since)
                     .group_by(JobRun.job_name, JobRun.status)).all()
    per: dict[str, dict[str, int]] = defaultdict(dict)
    for name, status, n in jobs:
        per[name][status] = n
    last_err = s.scalars(select(JobRun).where(JobRun.status == "error").order_by(desc(JobRun.started_at)).limit(5)).all()
    srcs = s.scalars(select(Source).where(Source.enabled.is_(True))).all()
    failing = [x.name for x in srcs if x.last_error_at and (not x.last_ok_at or x.last_error_at > x.last_ok_at)]
    worker_ok = lv["worker_ok"]
    errors_24h = sum(v.get("error", 0) for v in per.values())
    return {"worker_ok": worker_ok, "heartbeat_age_s": lv["heartbeat_age_s"], "heartbeat_at": lv["heartbeat_at"],
            "last_tick_at": lv["last_tick_at"], "last_tick_runner": lv["last_tick_runner"],
            "market_open": lv["market_open"], "stale_alert": lv["stale_alert"], "stale_minutes": lv["stale_minutes"],
            "phase": hb_details.get("phase"), "dry_run": hb_details.get("dry_run"), "jobs_24h": dict(per),
            "errors_24h": errors_24h, "recent_errors": [{"job": j.job_name, "at": _iso(j.started_at),
                                                        "error": _error_kind(j.error)} for j in last_err],
            "failing_sources": failing,
            "healthy": worker_ok and not failing and errors_24h <= 3}


def cost_per_day(s: Session, hosting_usd_per_day: float = 0.0) -> list[dict[str, Any]]:
    day = func.date(LlmUsage.created_at)
    rows = s.execute(select(day, func.count(), func.sum(LlmUsage.input_tokens), func.sum(LlmUsage.output_tokens),
                            func.sum(LlmUsage.thoughts_tokens), func.sum(LlmUsage.cost_usd))
                     .group_by(day).order_by(desc(day)).limit(30)).all()
    return [{"day": str(d), "calls": n, "input_tokens": int(i or 0), "output_tokens": int(o or 0) + int(th or 0),
             "paid_equivalent_usd": float(c or 0), "actual_usd": 0.0, "hosting_usd": hosting_usd_per_day}
            for d, n, i, o, th, c in rows]


def completed_count(s: Session) -> int:
    return s.scalar(select(func.count()).select_from(Trade).where(Trade.status == "closed", Trade.dry_run.is_(False),
                                                                  Trade.entry_qty > 0)) or 0


def recent_activity(s: Session, limit: int = 10) -> list[dict[str, Any]]:
    """Plain-language buys and sells for the family view (no internals)."""
    ev = []
    for t in s.scalars(select(Trade).where(Trade.dry_run.is_(False), Trade.entered_at.is_not(None))
                       .order_by(desc(Trade.entered_at)).limit(limit)):
        ev.append({"at": _iso(t.entered_at), "what": f"Bought {t.ticker}", "why": t.headline})
        if t.exited_at:
            r = _f(t.return_pct)
            ev.append({"at": _iso(t.exited_at), "what": f"Sold {t.ticker}",
                       "why": None if r is None else f"{'gain' if r >= 0 else 'loss'} of {abs(r):.1%}"})
    return sorted(ev, key=lambda x: x["at"] or "", reverse=True)[:limit]


def submission(s: Session, cfg=None) -> dict[str, Any]:
    """Footer badge. 'Ready for assessment' until the owner marks the form as submitted, either with the
    SUBMITTED_ON setting on the dashboard or with `anchorline mark-submitted` (stored in the database)."""
    from datetime import date

    on = getattr(cfg, "submitted_on", None) if cfg else None
    if not on:
        row = s.get(Heartbeat, "submission")
        on = ((row.details or {}).get("submitted_on") if row else None)
    try:
        d = date.fromisoformat(str(on)) if on else None
    except ValueError:
        d = None
    return {"submitted": d is not None, "on": f"{d.day} {d:%B %Y}" if d else None}


def model_quota(s: Session, now: datetime | None = None) -> dict[str, Any]:
    """Gemini free tier, today (quotas reset at midnight Pacific): calls per purpose and any quota blocks.
    When every model for decisions is blocked, new entries pause; exits never use the model."""
    from zoneinfo import ZoneInfo

    now = now or utcnow()
    pt = now.astimezone(ZoneInfo("America/Los_Angeles"))
    day0 = pt.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(ZoneInfo("UTC"))
    rows = s.execute(select(LlmUsage.purpose, LlmUsage.error).where(LlmUsage.created_at >= day0)).all()
    calls: dict[str, int] = defaultdict(int)
    blocks: dict[str, int] = defaultdict(int)
    last_block = None
    for purpose, err in rows:
        kind = (err or "").split(":", 1)[0]
        if kind in ("daily_quota", "rate_limited", "blocked_by_guard", "billing_or_tier"):
            blocks[kind] += 1
            last_block = kind
        if kind != "blocked_by_guard":
            calls[purpose] += 1
    paused = blocks.get("daily_quota", 0) > 0 or blocks.get("billing_or_tier", 0) > 0 or blocks.get("blocked_by_guard", 0) > 0
    return {"day_start": _iso(day0), "calls": dict(calls), "total": sum(calls.values()), "blocks": dict(blocks),
            "limited": paused, "last_block": last_block}


def today_line(s: Session, now: datetime | None = None) -> dict[str, Any]:
    """'What did the system do today' (US Eastern trading day), with the reason when nothing was bought."""
    from zoneinfo import ZoneInfo

    from anchorline.db.models import SignalRun

    now = now or utcnow()
    et = ZoneInfo("America/New_York")
    day = now.astimezone(et).date()
    start = datetime.combine(day, datetime.min.time(), et)
    news = s.scalar(select(func.count()).select_from(NewsItem).where(NewsItem.fetched_at >= start)) or 0
    dec = s.execute(select(Decision.status, Decision.stage, Decision.reason)
                    .where(Decision.created_at >= start, Decision.mode == "live")).all()
    bought = s.scalar(select(func.count()).select_from(Trade).where(Trade.dry_run.is_(False), Trade.entered_at >= start)) or 0
    sold = s.scalar(select(func.count()).select_from(Trade).where(Trade.dry_run.is_(False), Trade.exited_at >= start)) or 0
    runs = s.scalar(select(func.count()).select_from(SignalRun).where(SignalRun.started_at >= start)) or 0
    hb = s.get(Heartbeat, "worker")
    mkt_day = any(datetime.fromisoformat(o).astimezone(et).date() == day
                  for o, _ in ((hb.details or {}).get("sessions") or [])) if hb else None
    reasons: dict[str, int] = defaultdict(int)
    for status, stage, reason in dec:
        if status in ("rejected", "skipped"):
            reasons[(reason or stage or "other").split(":")[0][:60]] += 1
    top = sorted(reasons.items(), key=lambda kv: -kv[1])[:3]
    if bought or sold:
        why = None
    elif mkt_day is False:
        why = "The US market is closed today, so no trades are made (news is still read)."
    elif day < date_(2026, 12, 14):
        why = "Trading starts on Monday 14 December 2026; until then the system only reads news."
    elif dec:
        why = (f"{len(dec)} idea(s) were checked and none passed: "
               + ", ".join(f"{k} ({n})" for k, n in top) + ".")
    elif runs:
        why = "The decision step ran but no news item qualified as a trade idea."
    else:
        why = "The decision step has not run yet today."
    return {"day": day.isoformat(), "news": news, "ideas": len(dec), "bought": bought, "sold": sold,
            "why": why}


def date_(y: int, m: int, d: int):
    from datetime import date

    return date(y, m, d)


def evaluate(s: Session, acct: dict[str, Any], start: float, now: datetime | None = None) -> list[dict[str, Any]]:
    """Requirement-by-requirement checklist for the assessor, each with a live status and where to look."""
    from anchorline.db.models import Report

    now = now or utcnow()
    trades_all = s.scalars(select(Trade).where(Trade.dry_run.is_(False), Trade.entry_qty > 0)).all()
    closed = [t for t in trades_all if t.status == "closed"]
    linked = [t for t in trades_all if t.news_url and t.headline and t.news_published_at]
    reasoned = [t for t in linked if t.thesis and t.planned_exit_date and t.source_name]
    late = [t for t in closed if t.exit_deadline_session and t.exited_at
            and ensure_utc(t.exited_at).date() > t.exit_deadline_session]
    reports = s.scalar(select(func.count()).select_from(Report).where(Report.email_out_id.is_not(None))) or 0
    email_changes = s.scalar(select(func.count()).select_from(PolicyVersion).where(PolicyVersion.origin == "email")) or 0
    trust_n = s.scalar(select(func.count()).select_from(TrustUpdate)) or 0
    eq = acct.get("equity") or start
    cash = acct.get("cash")
    pos = acct.get("positions") or {}
    biggest = max((abs(p.get("mv") or 0) for p in pos.values()), default=0.0)
    lv = liveness(s, now)
    n = len(trades_all)
    rows = [
        ("Paper account only", "Enforced",
         "The worker refuses to start unless the trading URL is Alpaca's paper endpoint.", "/health"),
        ("Every position opened on a specific, linkable news event",
         "No trades yet" if not n else f"{len(linked)} of {n} trades have a news link", "Operator page, Trades", "/operator"),
        ("Sold within 3 trading days (entry day = day 1)",
         "No trades yet" if not closed else (f"{len(closed) - len(late)} of {len(closed)} closed on time"),
         "Each trade shows its planned exit and deadline.", "/operator"),
        ("No stock above 10% of equity (new positions 8% or less)",
         f"Largest holding now {biggest / eq:.1%} of equity" if eq else "-", "Checked by the risk engine before every order.", "/operator"),
        ("Never out of cash; keep a 10% cash floor",
         "-" if cash is None else f"Cash now {cash / eq:.0%} of equity", "Cash, not margin, is checked, counting open buy orders.", "/founder"),
        ("Long only: no shorting, margin, options or crypto", "Enforced",
         "Only US stocks are bought; sells never exceed shares held.", "/operator"),
        ("At least 20 completed trades by the final day (never forced)", f"{len(closed)} of 20",
         "Completed = opened and closed.", "/operator"),
        ("Every trade has a stored reason: headline, source, URL, time, thesis, planned exit",
         "No trades yet" if not n else f"{len(reasoned)} of {n} complete", "Operator page, Trades", "/operator"),
        ("All positions closed before the final close on the final day (23 Dec)", "Scheduled" if now.date().isoformat() < "2026-12-24" else
         ("Done" if not pos else f"{len(pos)} still open"), "New entries stop at 12:00 ET on 23 Dec; everything is sold from 15:30 ET.", "/founder"),
        ("No human input; recovers after a crash or restart",
         "Running" if lv["worker_ok"] else "Worker quiet", f"Runs every 2 minutes in market hours on GitHub Actions, independent of any PC; last run {lv['last_tick_at'] or '-'} UTC.", "/health"),
        ("Daily email report", f"{reports} sent", "Sent about 19:00 IST each trading day, including quiet days.", "/operator"),
        ("Obeys condition changes from the authorised squad email", f"{email_changes} change(s) applied",
         "Operator page, Policy versions and Email log.", "/operator"),
        ("Learns which sources to trust", f"{trust_n} trust update(s)", "Operator page, Source trust.", "/operator"),
        ("Live dashboard", "Live", "This site: read-only, no login.", "/"),
    ]
    return [{"req": r, "status": st, "evidence": ev, "href": h} for r, st, ev, h in rows]


IST_TZ = "Asia/Kolkata"


def _span(sec: float) -> str:
    m = max(0, int(sec // 60))
    d, rem = divmod(m, 1440)
    h, mm = divmod(rem, 60)
    return f"{d}d {h}h" if d else (f"{h}h {mm:02d}m" if h else f"{mm}m")


def ticker(s: Session, c: dict[str, Any], now: datetime | None = None) -> list[dict[str, Any]]:
    """The scrolling strip at the top of every page: market status with a countdown, the account, open
    positions with their move since entry, progress to 20 trades, the next daily report and the latest
    news the system read. Read-only and cheap (two small queries); never shows ids or addresses."""
    from zoneinfo import ZoneInfo

    now = now or utcnow()
    ist = ZoneInfo(IST_TZ)
    out: list[dict[str, Any]] = []
    hb = s.get(Heartbeat, "worker")
    sess = []
    for o, cl in ((hb.details or {}).get("sessions") or []) if hb else []:
        try:
            sess.append((ensure_utc(datetime.fromisoformat(o)), ensure_utc(datetime.fromisoformat(cl))))
        except (TypeError, ValueError):
            continue
    cur = next(((o, cl) for o, cl in sess if o <= now < cl), None)
    nxt = next(((o, cl) for o, cl in sess if o > now), None)
    if cur:
        out.append({"k": "US market", "v": f"Open, closes {cur[1].astimezone(ist):%H:%M} IST (in {_span((cur[1] - now).total_seconds())})", "cls": "up"})
    elif nxt:
        out.append({"k": "US market", "v": f"Closed, opens {nxt[0].astimezone(ist):%a %H:%M} IST (in {_span((nxt[0] - now).total_seconds())})", "cls": ""})
    a = c.get("acct") or {}
    if a.get("available"):
        out.append({"k": "Portfolio", "v": f"${a['equity']:,.0f}", "cls": ""})
        if a.get("today_pct") is not None:
            p = a["today_pct"] * 100
            out.append({"k": "Today", "v": f"{p:+.2f}%", "cls": "up" if p > 0 else ("dn" if p < 0 else "")})
        if a.get("equity"):
            out.append({"k": "Cash", "v": f"{a['cash'] / a['equity'] * 100:.0f}% of equity (floor 10%)", "cls": ""})
    for p in c.get("open") or []:
        q, e, mv = p.get("qty"), p.get("entry_price"), p.get("market_value")
        if q and e and mv:
            r = (mv / (q * e) - 1) * 100
            out.append({"k": p["ticker"], "v": f"{r:+.2f}% since entry, sell by {p.get('deadline') or '-'}",
                        "cls": "up" if r > 0 else ("dn" if r < 0 else "")})
        else:
            out.append({"k": p["ticker"], "v": p.get("status") or "open", "cls": ""})
    out.append({"k": "Trades completed", "v": f"{c.get('n_done', 0)} of 20", "cls": ""})
    for o, _ in sess:
        r = o.astimezone(ist).replace(hour=19, minute=0, second=0, microsecond=0)
        if r > now:
            out.append({"k": "Next daily report", "v": f"{r:%a %d %b} 19:00 IST", "cls": ""})
            break
    try:
        news = s.scalars(select(NewsItem).where(NewsItem.status == "accepted", NewsItem.scope == "company")
                         .order_by(desc(NewsItem.published_at)).limit(3)).all()
    except Exception:  # noqa: BLE001 - an older database without these columns
        news = []
    for n in news:
        syms = ((n.tickers or {}).get("symbols") or [])[:2]
        h = (n.headline or "").strip()
        out.append({"k": "News" + (f" {'/'.join(syms)}" if syms else ""), "v": h[:90] + ("..." if len(h) > 90 else ""),
                    "cls": "", "href": n.url})
    return out
