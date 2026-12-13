from __future__ import annotations

import threading
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from anchorline.db.models import Base, Heartbeat
from anchorline.scheduler.worker import acquire_single_instance_lock, beat
from anchorline.timeutil import utcnow
from anchorline.web import app as webapp


def _sf():
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    return sessionmaker(bind=eng, expire_on_commit=False)


def _client(sf, monkeypatch):
    monkeypatch.setattr(webapp, "get_session_factory", lambda: sf)
    return TestClient(webapp.app)


def test_health_no_heartbeat(monkeypatch):
    r = _client(_sf(), monkeypatch).get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "no_heartbeat"


def test_worker_beat_shows_on_health(monkeypatch):
    sf = _sf()
    beat(sf, details={"environment": "development", "dry_run": True, "version": "0.1.0"})
    beat(sf, details={"environment": "development", "dry_run": True, "version": "0.1.0"})  # upsert, not duplicate
    with sf() as s:
        assert s.query(Heartbeat).count() == 1
    body = _client(sf, monkeypatch).get("/health").json()
    assert body["status"] == "ok"
    assert body["worker_last_heartbeat"]["ist"].endswith("IST")
    assert body["worker_dry_run"] is True


def test_stale_heartbeat(monkeypatch):
    sf = _sf()
    with sf() as s:
        s.add(Heartbeat(component="worker", last_beat_at=utcnow() - timedelta(minutes=90), details={}))
        s.commit()
    assert _client(sf, monkeypatch).get("/health").json()["status"] == "worker_stale"


def test_stale_during_market_hours_and_age_never_negative(monkeypatch):
    now = utcnow()
    sf = _sf()
    with sf() as s:
        s.add(Heartbeat(component="worker", last_beat_at=now - timedelta(minutes=20),
                        details={"sessions": [[(now - timedelta(hours=1)).isoformat(), (now + timedelta(hours=2)).isoformat()]]}))
        s.commit()
    body = _client(sf, monkeypatch).get("/health").json()
    assert body["status"] == "stale_during_market_hours" and body["market_open"] is True
    with sf() as s:
        s.get(Heartbeat, "worker").last_beat_at = now + timedelta(seconds=30)  # worker clock slightly ahead
        s.commit()
    body = _client(sf, monkeypatch).get("/health").json()
    assert body["worker_heartbeat_age_seconds"] == 0 and body["last_tick_age_seconds"] == 0


def test_health_db_down_hides_details(monkeypatch):
    def broken():
        raise RuntimeError("postgresql://ro:secretpw@host/db unreachable")

    monkeypatch.setattr(webapp, "get_session_factory", broken)
    r = TestClient(webapp.app).get("/health")
    assert r.status_code == 503
    assert "secretpw" not in r.text


def test_landing_page_has_disclaimer(monkeypatch):
    r = _client(_sf(), monkeypatch).get("/")
    assert r.status_code == 200
    assert "Not investment advice" in r.text


def test_web_app_imports_no_trading_modules():
    import subprocess
    import sys

    code = (
        "import sys; sys.path.insert(0, 'src'); import anchorline.web.app; "
        "bad=[m for m in sys.modules if m.split('.')[0] in ('alpaca','google','resend') "
        "or m.startswith(('anchorline.broker','anchorline.execution','anchorline.email','anchorline.signals'))]; "
        "print(bad); sys.exit(1 if bad else 0)"
    )
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1]
    r = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_lock_is_noop_on_sqlite():
    eng = create_engine("sqlite://")
    assert acquire_single_instance_lock(eng) is None


def test_run_worker_beats_and_stops(settings, tmp_path):
    from anchorline.scheduler.worker import run_worker

    db = tmp_path / "w.sqlite"
    settings = settings.model_copy(update={"database_url": type(settings.database_url)(f"sqlite:///{db}")})
    Base.metadata.create_all(create_engine(f"sqlite:///{db}"))
    stop = threading.Event()
    class NoJobs:  # no network in tests: a market calendar with no sessions, no jobs
        def sessions(self, a, b):
            return []

    hb = tmp_path / "hb.txt"
    t = threading.Thread(target=run_worker, args=(settings,), kwargs={"interval_seconds": 0.05, "stop": stop,
                                                                     "live": NoJobs(), "heartbeat_file": hb})
    t.start()
    import time

    time.sleep(0.3)
    stop.set()
    t.join(5)
    assert not t.is_alive()
    with sessionmaker(bind=create_engine(f"sqlite:///{db}"))() as s:
        beat_row = s.get(Heartbeat, "worker")
        assert beat_row is not None and beat_row.details["dry_run"] is True and beat_row.details["phase"] == "overnight"
    assert hb.read_text(encoding="utf-8")
