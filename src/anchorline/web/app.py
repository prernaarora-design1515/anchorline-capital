"""Dashboard web app (Vercel). Read-only: it only SELECTs from the shared database.

It imports nothing from broker, signals, execution or email, and its settings hold only
the read-only database URL.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from functools import lru_cache

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import select

from anchorline.db.models import Heartbeat
from anchorline.timeutil import ensure_utc, fmt_triple, utcnow

STALE_AFTER = timedelta(minutes=5)
# Pages: the CDN serves a copy up to 30 s old as fresh; after that it may serve the last copy once more while it
# re-renders in the background (up to 5 min), so a click never waits for the database. /health stays no-store.
CACHE_PAGE = "public, max-age=0, s-maxage=30, stale-while-revalidate=300"

app = FastAPI(title="Anchorline Capital dashboard", docs_url=None, redoc_url=None, openapi_url=None)


@lru_cache(maxsize=1)
def _session_factory():
    from anchorline.config import WebSettings
    from anchorline.db.engine import make_engine, make_session_factory

    settings = WebSettings()
    return make_session_factory(make_engine(settings.sqlalchemy_url, serverless=True))


def get_session_factory():
    """Overridden in tests."""
    return _session_factory()


def _health_payload() -> tuple[dict, int]:
    from anchorline.web.data import liveness

    now = utcnow()
    try:
        with get_session_factory()() as s:
            lv = liveness(s, now)
    except Exception as e:  # noqa: BLE001 - never leak connection details
        return {"status": "db_unreachable", "error": type(e).__name__, "checked_at": fmt_triple(now)}, 503
    if lv["heartbeat_at"] is None:
        return {"status": "no_heartbeat", "worker_last_heartbeat": None, "checked_at": fmt_triple(now)}, 200
    d = lv["details"]
    status = "ok" if lv["worker_ok"] else ("stale_during_market_hours" if lv["stale_alert"] else "worker_stale")
    return (
        {
            "status": status,
            "worker_last_heartbeat": fmt_triple(ensure_utc(datetime.fromisoformat(lv["heartbeat_at"]))),
            "worker_heartbeat_age_seconds": lv["heartbeat_age_s"],
            "last_tick": fmt_triple(ensure_utc(datetime.fromisoformat(lv["last_tick_at"]))) if lv["last_tick_at"] else None,
            "last_tick_age_seconds": lv["last_tick_age_s"],
            "last_tick_runner": lv["last_tick_runner"],
            "market_open": lv["market_open"],
            "worker_environment": d.get("environment"),
            "worker_dry_run": d.get("dry_run"),
            "worker_version": d.get("version"),
            "checked_at": fmt_triple(now),
        },
        200,
    )


@app.get("/health")
def health() -> JSONResponse:
    payload, code = _health_payload()
    return JSONResponse(payload, status_code=code, headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------------------------------------- pages (M8)
def _settings():
    from anchorline.config import WebSettings

    try:
        return WebSettings()
    except Exception:  # noqa: BLE001 - tests without env: defaults are enough for display
        return None


def _env():
    from zoneinfo import ZoneInfo

    from jinja2 import DictLoader, Environment, select_autoescape

    from anchorline.web.templates import TEMPLATES

    ist, et = ZoneInfo("Asia/Kolkata"), ZoneInfo("America/New_York")
    env = Environment(loader=DictLoader(TEMPLATES), autoescape=select_autoescape(default=True, default_for_string=True))

    def _dt(v):
        from datetime import datetime

        if not v:
            return None
        return ensure_utc(datetime.fromisoformat(v) if isinstance(v, str) else v)

    env.filters.update({
        "money": lambda v: "-" if v is None else f"${float(v):,.2f}",
        "money_signed": lambda v: "-" if v is None else f"{'+' if float(v) >= 0 else '-'}${abs(float(v)):,.2f}",
        "pct": lambda v: "-" if v is None else f"{float(v) * 100:+.2f}%",
        "pct_plain": lambda v: "-" if v is None else f"{float(v) * 100:.1f}%",
        "num": lambda v: "-" if v is None else f"{float(v):g}",
        "cls": lambda v: "" if v is None else ("up" if float(v) > 0 else "dn" if float(v) < 0 else ""),
        "when": lambda v: "-" if not _dt(v) else f"{_dt(v).astimezone(ist):%d %b %H:%M} IST / {_dt(v).astimezone(et):%d %b %H:%M} ET",
        "when_short": lambda v: "-" if not _dt(v) else f"{_dt(v).astimezone(ist):%d %b %H:%M} IST",
    })
    return env


ENV = _env()


def _page(name: str, build) -> HTMLResponse:
    now = utcnow()
    try:
        with get_session_factory()() as s:
            ctx = build(s)
    except Exception as e:  # noqa: BLE001 - never leak connection details
        from pydantic import ValidationError

        msg = ("The dashboard is deployed but its read-only database connection (DATABASE_URL_READONLY) "
               "is not configured yet." if isinstance(e, ValidationError) else
               f"The database cannot be reached right now ({type(e).__name__}). Please try again shortly.")
        html = ENV.get_template("base").render(title="Unavailable", updated=now).replace(
            "</main>", f"<p>{msg}</p></main>")
        return HTMLResponse(html, status_code=503, headers={"Cache-Control": "no-store"})
    return HTMLResponse(ENV.get_template(name).render(**ctx),
                        headers={"Cache-Control": CACHE_PAGE})


def _common(s) -> dict:
    from anchorline.web import data

    cfg = _settings()
    start = cfg.pilot_starting_equity if cfg else 100_000.0
    acct = data.account(s, start)
    opn = data.open_positions(s, acct) if acct.get("available") else data.open_positions(s, {})
    c = {"acct": acct, "open": opn, "n_open": len(opn), "n_done": data.completed_count(s),
         "health": data.health(s), "updated": acct.get("as_of"), "start": start, "cfg": cfg,
         "submission": data.submission(s, cfg)}
    c["ticker"] = data.ticker(s, c)
    return c


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    return _page("index", lambda s: {**_common(s), "title": "Home"})


@app.get("/founder", response_class=HTMLResponse)
def founder() -> HTMLResponse:
    from anchorline.web import data

    return _page("summary", lambda s: {**_common(s), "title": "Founder", "today": data.today_line(s)})


@app.get("/summary", response_class=HTMLResponse)
def summary() -> HTMLResponse:
    return founder()  # old address, kept so earlier links still work


@app.get("/family", response_class=HTMLResponse)
def family() -> HTMLResponse:
    from anchorline.web import data

    def build(s):
        c = _common(s)
        cfg = c["cfg"]
        num, den = (cfg.family_share_numerator, cfg.family_share_denominator) if cfg else (1, 14)
        frac = num / den
        a = c["acct"]
        eq = a.get("equity", c["start"])
        cash = a.get("cash", c["start"])
        hold = [{"name": sym, "value": p["mv"] * frac} for sym, p in (a.get("positions") or {}).items() if p["mv"]]
        hold.append({"name": "Cash", "value": cash * frac})
        total = sum(h["value"] for h in hold) or 1
        for h in hold:
            h["weight"] = h["value"] / total
        fam = {"value": eq * frac, "start": c["start"] * frac, "abs": (eq - c["start"]) * frac,
               "ret": a.get("return_pct"), "today": (a.get("today_abs") or 0) * frac, "today_pct": a.get("today_pct"),
               "holdings": [h for h in hold if h["name"] != "Cash" or len(hold) > 1]}
        return {**c, "title": "Family", "fam": fam, "share": {"num": num, "den": den, "frac": frac},
                "activity": data.recent_activity(s)}
    return _page("family", build)


@app.get("/operator", response_class=HTMLResponse)
def operator() -> HTMLResponse:
    from anchorline.web import data

    def build(s):
        c = _common(s)
        cv = data.curve(s, c["start"])
        mails, sent = data.email_log(s)
        return {**c, "title": "Operator", "chart": data.svg_curve(cv), "cs": data.curve_summary(cv), "has_spy": cv["has_spy"],
                "trades": data.trades(s), "ideas": data.ideas_not_taken(s), "sources": data.sources(s),
                "trust": data.trust_changes(s), "events": data.by_event(s), "policies": data.policy_versions(s),
                "mails": mails, "sent": sent, "costs": data.cost_per_day(s), "quota": data.model_quota(s)}
    return _page("operator", build)


@app.get("/evaluate", response_class=HTMLResponse)
def evaluate() -> HTMLResponse:
    from anchorline.web import data

    def build(s):
        c = _common(s)
        return {**c, "title": "Evaluate", "checks": data.evaluate(s, c["acct"], c["start"])}
    return _page("evaluate", build)


@app.get("/karthik", response_class=HTMLResponse)
def karthik() -> HTMLResponse:
    return operator()


@app.get("/anand", response_class=HTMLResponse)
def anand() -> HTMLResponse:
    return founder()
