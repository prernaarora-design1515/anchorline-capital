"""Dashboard web app (Vercel). Read-only: it only SELECTs from the shared database.

It imports nothing from broker, signals, execution or email, and its settings hold only
the read-only database URL.
"""

from __future__ import annotations

from datetime import timedelta
from functools import lru_cache

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import select

from anchorline.db.models import Heartbeat
from anchorline.timeutil import ensure_utc, fmt_triple, utcnow

STALE_AFTER = timedelta(minutes=5)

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
    now = utcnow()
    try:
        with get_session_factory()() as s:
            hb = s.execute(select(Heartbeat).where(Heartbeat.component == "worker")).scalar_one_or_none()
    except Exception as e:  # noqa: BLE001 - never leak connection details
        return {"status": "db_unreachable", "error": type(e).__name__, "checked_at": fmt_triple(now)}, 503
    if hb is None:
        return {"status": "no_heartbeat", "worker_last_heartbeat": None, "checked_at": fmt_triple(now)}, 200
    last = ensure_utc(hb.last_beat_at)
    age = (now - last).total_seconds()
    details = hb.details or {}
    return (
        {
            "status": "ok" if age <= STALE_AFTER.total_seconds() else "worker_stale",
            "worker_last_heartbeat": fmt_triple(last),
            "worker_heartbeat_age_seconds": int(age),
            "worker_environment": details.get("environment"),
            "worker_dry_run": details.get("dry_run"),
            "worker_version": details.get("version"),
            "checked_at": fmt_triple(now),
        },
        200,
    )


@app.get("/health")
def health() -> JSONResponse:
    payload, code = _health_payload()
    return JSONResponse(payload, status_code=code, headers={"Cache-Control": "no-store"})


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    payload, _ = _health_payload()
    hb = payload.get("worker_last_heartbeat") or {}
    html = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Anchorline Capital</title>
<style>body{{font-family:system-ui,sans-serif;max-width:40rem;margin:2rem auto;padding:0 1rem;line-height:1.5}}
.k{{color:#555}}</style></head><body>
<h1>Anchorline Capital</h1>
<p><em>Paper-trading learning exercise. Not investment advice.</em></p>
<p>The dashboard is under construction (milestone M0). System health:</p>
<ul>
<li><span class="k">Status:</span> {payload.get("status")}</li>
<li><span class="k">Worker last heartbeat:</span> {hb.get("ist") or "none yet"} / {hb.get("et") or "-"}</li>
<li><span class="k">Last updated:</span> {payload["checked_at"]["ist"]}</li>
</ul>
<p><a href="/health">/health (JSON)</a></p>
</body></html>"""
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})
