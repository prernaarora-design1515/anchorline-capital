"""The always-on worker process: paper guard, single-instance lock, heartbeat, and (M4) the scheduler.

`anchorline worker` runs this loop. `anchorline supervise` (scheduler/watchdog.py) runs the worker as a
child process and restarts it if it exits or its heartbeat file goes stale.
"""

from __future__ import annotations

import signal
from datetime import date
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


def build_scheduler(settings: WorkerSettings, session_factory, *, live: Any = None, runner: str = "worker",
                    heartbeat_file: Any = None):
    import os
    import socket
    from pathlib import Path

    from anchorline import __version__
    from anchorline.scheduler.loop import Scheduler
    from anchorline.scheduler.plan import ORDER

    if live is None:
        from anchorline.scheduler.live_jobs import LiveJobs

        live = LiveJobs(session_factory, settings)
    return Scheduler(
        session_factory, {n: getattr(live, n) for n in ORDER if hasattr(live, n)},
        sessions=live.sessions, now=utcnow, after_close=getattr(live, "after_close", None),
        holder=f"{runner}:{socket.gethostname()}-{os.getpid()}", runner=runner,
        heartbeat_file=Path(heartbeat_file) if heartbeat_file else None,
        beat_details={"version": __version__, "environment": settings.environment, "dry_run": settings.dry_run,
                      "kill_switch": settings.kill_switch, "started_at": utcnow().isoformat()},
        reports=live if hasattr(live, "due_reports") else None,
    )


def run_tick(settings: WorkerSettings, *, runner: str = "tick", live: Any = None) -> int:
    """One tick: take the lease, run every job that is due, record it, release the lease, exit.

    Safe to start from anywhere (GitHub Actions, the PC, by hand): the lease means only one tick works at
    a time, and job_runs keys mean nothing is done twice. Returns 0, or 1 if a job failed.
    """
    from anchorline.db.engine import make_engine, make_session_factory

    assert_paper(settings.alpaca_base_url, paper_flag=True)
    engine = make_engine(settings.sqlalchemy_url)
    sched = build_scheduler(settings, make_session_factory(engine), live=live, runner=runner)
    try:
        rep = sched.tick()
        log.info("tick", runner=runner, phase=rep.phase, standby=rep.standby,
                 ran={o.name: o.status for o in rep.outcomes if o.status != "done_before"})
        return 1 if rep.errors else 0
    finally:
        try:
            sched.release()
        except Exception:  # noqa: BLE001
            pass
        engine.dispose()


# After the pilot nothing may keep the free database awake: Neon's free plan has 100 compute-hours a month and a
# worker that never stops used them all up on 17 Dec 2026. All positions are closed by the final day (23 Dec,
# extended from 18 Dec); the last days leave room for the final report. The dashboard still reads the database on demand.
PILOT_LAST_WORKER_DAY_UTC = date(2026, 12, 25)


def pilot_over(now=None) -> bool:
    return (now or utcnow()).date() > PILOT_LAST_WORKER_DAY_UTC


# Loop mode (GitHub Actions): one job stays alive for most of its 6-hour limit and ticks on its own clock,
# so it does not depend on GitHub's best-effort cron. The workflow queues its own successor when it starts,
# so runs chain around the clock. Overnight it ticks rarely so the free database can sleep.
LOOP_ACTIVE_SECONDS = 120
LOOP_IDLE_SECONDS = 900


def loop_interval(phase_name: str) -> int:
    return LOOP_ACTIVE_SECONDS if phase_name in ACTIVE_PHASES else LOOP_IDLE_SECONDS


def run_loop(settings: WorkerSettings, *, minutes: float, runner: str = "github-actions", live: Any = None,
             sleep=None, clock=None) -> int:
    """Tick repeatedly until `minutes` have passed, releasing the lease after every tick (so the PC standby or
    another runner can take over the moment this one stops). One failing tick never ends the loop."""
    import time as _time

    from anchorline.db.engine import make_engine, make_session_factory

    assert_paper(settings.alpaca_base_url, paper_flag=True)
    sleep = sleep or _time.sleep
    clock = clock or _time.monotonic
    engine = make_engine(settings.sqlalchemy_url)
    sched = build_scheduler(settings, make_session_factory(engine), live=live, runner=runner)
    end = clock() + minutes * 60
    n = errors = 0
    try:
        while True:
            ph = "calendar_unknown"
            try:
                rep = sched.tick()
                ph = rep.phase or ph
                n += 1
                errors += bool(rep.errors)
                log.info("tick", runner=runner, phase=rep.phase, standby=rep.standby,
                         ran={o.name: o.status for o in rep.outcomes if o.status != "done_before"})
            except Exception as e:  # noqa: BLE001 - keep looping; the next tick retries
                errors += 1
                log.error("tick_failed", runner=runner, error=type(e).__name__, detail=str(e)[:300])
                try:
                    ph = sched.current_phase()
                except Exception:  # noqa: BLE001
                    pass
            finally:
                try:
                    sched.release()
                except Exception:  # noqa: BLE001
                    pass
            wait = loop_interval(ph)
            left = end - clock()
            if left <= wait:
                break
            sleep(wait)
    finally:
        engine.dispose()
    log.info("loop_done", runner=runner, ticks=n, ticks_with_errors=errors)
    return 0


# Standby (the PC): tick only when no other runner has ticked for this long. Overnight GitHub ticks every
# 30 min, so the PC waits longer there; this also lets the free database sleep between ticks.
STANDBY_GRACE = {"active": 420, "overnight": 2400}
# When the primary runner (GitHub Actions) has not been seen at all for a while (its schedule can be delayed
# or not started yet), the PC stops waiting politely and ticks every 2 minutes in active phases. The lease
# and job_runs keys still prevent any double work, and as soon as GitHub ticks again the PC falls back.
STANDBY_GRACE_ALONE = {"active": 120, "overnight": 2400}
PRIMARY_RUNNER = "github-actions"
PRIMARY_SILENT_AFTER = 1200  # seconds without any tick record from the primary
STANDBY_RECHECK = 300


def standby_grace(active: bool, primary_last, now) -> int:
    """Seconds the standby waits after the last tick before it ticks itself."""
    alone = primary_last is None or (now - primary_last).total_seconds() >= PRIMARY_SILENT_AFTER
    return (STANDBY_GRACE_ALONE if alone else STANDBY_GRACE)["active" if active else "overnight"]


def primary_last_seen(session_factory, runner: str = PRIMARY_RUNNER):
    """Start time of the latest tick record (standby or not) from the primary runner: proof its schedule runs."""
    from sqlalchemy import select

    from anchorline.db.models import Tick
    from anchorline.timeutil import ensure_utc

    with session_factory() as s:
        t = s.scalar(select(Tick.started_at).where(Tick.runner == runner).order_by(Tick.started_at.desc()).limit(1))
    return ensure_utc(t) if t else None
ACTIVE_PHASES = ("premarket", "opening_wait", "session", "closing", "after_close", "calendar_unknown")


def last_tick(session_factory):
    """Start time of the latest tick (by any runner, including us) that held the lease and did work."""
    from sqlalchemy import select

    from anchorline.db.models import Tick
    from anchorline.timeutil import ensure_utc

    with session_factory() as s:
        t = s.scalar(select(Tick.started_at).where(Tick.standby.is_(False))
                     .order_by(Tick.started_at.desc()).limit(1))
    return ensure_utc(t) if t else None


def run_worker(settings: WorkerSettings, *, interval_seconds: float = 20, stop: threading.Event | None = None,
               live: Any = None, heartbeat_file: Any = None, standby: bool = False) -> None:
    import socket
    from pathlib import Path

    from anchorline import __version__
    from anchorline.db.engine import make_engine, make_session_factory
    from anchorline.email.notify import notify_operator
    from anchorline.scheduler.loop import WorkerUnhealthy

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

    from datetime import timedelta

    hb = Path(heartbeat_file) if heartbeat_file else Path("var") / "worker.heartbeat"
    sched = build_scheduler(settings, session_factory, live=live, runner=f"pc-{socket.gethostname()}"[:60],
                            heartbeat_file=hb)
    log.info("worker_started", environment=settings.environment, dry_run=settings.dry_run, version=__version__,
             standby=standby)
    next_check = None  # standby: when to look at the database again
    code = 0
    try:
        while not stop.is_set():
            try:
                due = True
                if standby:
                    sched._touch_file()  # the watchdog sees we are alive even while we wait
                    now = utcnow()
                    if next_check is not None and now < next_check:
                        due = False
                    else:
                        grace = standby_grace(sched.current_phase() in ACTIVE_PHASES,
                                              primary_last_seen(session_factory), now)
                        last = last_tick(session_factory)
                        due = last is None or (now - last).total_seconds() >= grace
                        # re-look at least every 5 min, so a phase change (overnight -> premarket) or the
                        # primary going silent is noticed quickly
                        next_check = None if due else min(last + timedelta(seconds=grace),
                                                          now + timedelta(seconds=STANDBY_RECHECK))
                if due:
                    rep = sched.tick()
                    log.info("tick", phase=rep.phase, standby=rep.standby,
                             ran={o.name: o.status for o in rep.outcomes if o.status != "done_before"})
                    if standby:
                        sched.release()  # hand the lease back so the primary runner can work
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
