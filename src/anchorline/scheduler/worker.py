"""The always-on worker process: paper guard, single-instance lock, heartbeat, and (M4) the scheduler.

`anchorline worker` runs this loop. `anchorline supervise` (scheduler/watchdog.py) runs the worker as a
child process and restarts it if it exits or its heartbeat file goes stale.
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


EXIT_UNHEALTHY = 3


def run_worker(settings: WorkerSettings, *, interval_seconds: float = 20, stop: threading.Event | None = None,
               live: Any = None, heartbeat_file: Any = None) -> None:
    import os
    import socket
    from pathlib import Path

    from anchorline import __version__
    from anchorline.db.engine import make_engine, make_session_factory
    from anchorline.email.notify import notify_operator
    from anchorline.scheduler.loop import Scheduler, WorkerUnhealthy
    from anchorline.scheduler.plan import ORDER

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

    if live is None:
        from anchorline.scheduler.live_jobs import LiveJobs

        live = LiveJobs(session_factory, settings)
    started = utcnow().isoformat()
    sched = Scheduler(
        session_factory, {n: getattr(live, n) for n in ORDER if hasattr(live, n)},
        sessions=live.sessions, now=utcnow, after_close=getattr(live, "after_close", None),
        holder=f"{socket.gethostname()}-{os.getpid()}",
        heartbeat_file=Path(heartbeat_file) if heartbeat_file else Path("var") / "worker.heartbeat",
        beat_details={"version": __version__, "environment": settings.environment, "dry_run": settings.dry_run,
                      "kill_switch": settings.kill_switch, "started_at": started},
        reports=live if hasattr(live, "due_reports") else None,
    )
    log.info("worker_started", environment=settings.environment, dry_run=settings.dry_run, version=__version__)
    code = 0
    try:
        while not stop.is_set():
            try:
                rep = sched.tick()
                log.info("tick", phase=rep.phase, standby=rep.standby,
                         ran={o.name: o.status for o in rep.outcomes if o.status != "done_before"})
            except WorkerUnhealthy as e:
                log.error("worker_unhealthy", error=str(e))
                notify_operator(session_factory, settings, key=f"unhealthy:{utcnow():%Y-%m-%dT%H}",
                                subject="worker unhealthy, restarting",
                                body=f"The worker stopped itself after repeated job failures and will be restarted "
                                     f"by the watchdog.\n\n{e}\n\nCheck job_runs for details.")
                code = EXIT_UNHEALTHY
                break
            except Exception as e:  # noqa: BLE001 - e.g. database briefly unreachable; next tick retries
                log.error("tick_failed", error=type(e).__name__, detail=str(e)[:300])
            stop.wait(interval_seconds)
    finally:
        try:
            sched.release()
        except Exception:  # noqa: BLE001
            pass
        if lock_conn is not None:
            lock_conn.close()
        engine.dispose()
        log.info("worker_stopped", exit_code=code)
    if code:
        raise SystemExit(code)
