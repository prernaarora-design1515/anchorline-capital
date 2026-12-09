"""The always-on worker process.

M0 scope: paper guard, single-instance lock, heartbeat. The trading cycle arrives in M4.
"""

from __future__ import annotations

import signal
import threading
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session

from anchorline.config import WorkerSettings, assert_paper
from anchorline.db.models import Heartbeat
from anchorline.log import get_logger
from anchorline.timeutil import utcnow

log = get_logger("anchorline.worker")

# Arbitrary constant; one worker per database may hold it.
WORKER_LOCK_KEY = 0x414E43484F52  # "ANCHOR"


class DuplicateWorkerError(RuntimeError):
    pass


def acquire_single_instance_lock(engine: Engine) -> Connection | None:
    """Hold a session-level Postgres advisory lock for the life of the process.

    Needs the DIRECT (non-pooler) host. Returns the connection that holds the lock
    (keep it open), or None on non-Postgres databases (tests).
    """
    if engine.dialect.name != "postgresql":
        return None
    conn = engine.connect()
    got = conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": WORKER_LOCK_KEY}).scalar()
    conn.commit()
    if not got:
        conn.close()
        raise DuplicateWorkerError("another worker already holds the lock; exiting")
    return conn


def beat(session_factory: Any, component: str = "worker", details: dict | None = None) -> None:
    with session_factory() as s:  # type: Session
        hb = s.get(Heartbeat, component)
        now = utcnow()
        if hb is None:
            s.add(Heartbeat(component=component, last_beat_at=now, details=details))
        else:
            hb.last_beat_at = now
            hb.details = details
        s.commit()


def run_worker(settings: WorkerSettings, *, interval_seconds: float = 60, stop: threading.Event | None = None) -> None:
    from anchorline import __version__
    from anchorline.db.engine import make_engine, make_session_factory

    assert_paper(settings.alpaca_base_url, paper_flag=True)
    engine = make_engine(settings.sqlalchemy_url)
    lock_conn = acquire_single_instance_lock(engine)
    session_factory = make_session_factory(engine)

    stop = stop or threading.Event()

    def _handle(signum, _frame):
        log.info("worker_stopping", signal=signum)
        stop.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _handle)
        except ValueError:  # not in main thread (tests)
            pass

    started = utcnow().isoformat()
    log.info("worker_started", environment=settings.environment, dry_run=settings.dry_run, version=__version__)
    errors = 0
    try:
        while not stop.is_set():
            try:
                beat(
                    session_factory,
                    details={
                        "version": __version__,
                        "environment": settings.environment,
                        "dry_run": settings.dry_run,
                        "kill_switch": settings.kill_switch,
                        "started_at": started,
                    },
                )
                errors = 0
                log.info("heartbeat")
            except Exception as e:  # noqa: BLE001 - keep running; watchdog arrives in M4
                errors += 1
                log.error("heartbeat_failed", error=type(e).__name__, detail=str(e)[:300], consecutive=errors)
            stop.wait(interval_seconds)
    finally:
        if lock_conn is not None:
            lock_conn.close()
        engine.dispose()
        log.info("worker_stopped")
