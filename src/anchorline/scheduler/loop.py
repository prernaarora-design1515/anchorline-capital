"""The scheduler: one `tick()` every ~20 s decides which jobs are due and runs them through job_runs.

Restart-safe by construction: work is keyed by time bucket (job_runs), trading state lives in the
database and at the broker, and the executor's first step every cycle is to reconcile. After a
restart the next tick simply runs whatever is due now; overdue exits are handled by the executor
(`time_overdue`) as soon as the market is open, and a missed after-close job for the last session
is caught up.
"""

from __future__ import annotations

import threading
import time

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from anchorline.db.models import JobRun, Lease
from anchorline.execution.broker import ET, SessionDay, calendar_window, session_for
from anchorline.log import get_logger
from anchorline.scheduler.jobs import JobOutcome, run_job
from anchorline.scheduler.plan import CADENCE, ORDER, REPORT_RETRY_MINUTES, bucket_key, phase
from anchorline.scheduler.worker import beat
from anchorline.timeutil import ensure_utc

log = get_logger("anchorline.scheduler")
LEASE = "scheduler"


class WorkerUnhealthy(RuntimeError):
    """Raised after too many consecutive failing ticks; the process exits and the watchdog restarts it."""


@dataclass
class TickReport:
    phase: str = "unknown"
    standby: bool = False
    outcomes: list[JobOutcome] = field(default_factory=list)

    @property
    def errors(self) -> list[JobOutcome]:
        return [o for o in self.outcomes if o.status in ("error", "gave_up")]


class Scheduler:
    def __init__(self, sf: sessionmaker, jobs: dict[str, Callable[[], dict]], *,
                 sessions: Callable[[date, date], list[SessionDay]], now: Callable[[], datetime],
                 after_close: Callable[[SessionDay], dict] | None = None, holder: str = "worker",
                 heartbeat_file: Path | None = None, max_error_ticks: int = 5, lease_seconds: int = 180,
                 beat_details: dict | None = None, reports=None, job_max_seconds: float = 900.0,
                 keepalive_seconds: float = 30.0):
        self.sf, self.jobs, self._sessions, self._now = sf, jobs, sessions, now
        self.after_close, self.holder, self.hb_file = after_close, holder, heartbeat_file
        self.max_error_ticks, self.lease_seconds = max_error_ticks, lease_seconds
        self.beat_details = beat_details or {}
        # reports: object with due_reports(now, cal) -> [(kind, date)] (already-sent ones filtered out)
        # and report(kind, date) -> dict. Optional (tests and the M0 worker run without it).
        self.reports = reports
        # A long job (signals: many market-data and LLM calls) keeps the heartbeat fresh, but only up to
        # job_max_seconds: a job stuck longer than that stops beating and the watchdog restarts us.
        self.job_max_seconds, self.keepalive_seconds = job_max_seconds, keepalive_seconds
        self.error_ticks = 0
        self._cal: tuple[date, list[SessionDay]] | None = None

    @property
    def now(self) -> datetime:
        return ensure_utc(self._now())

    # ------------------------------------------------------------------ lease (no overlapping schedulers)
    def _lease(self) -> bool:
        now, exp = self.now, self.now + timedelta(seconds=self.lease_seconds)
        with self.sf() as s:
            n = s.execute(update(Lease).where(Lease.name == LEASE)
                          .where((Lease.holder == self.holder) | (Lease.expires_at < now))
                          .values(holder=self.holder, expires_at=exp)).rowcount
            if n:
                s.commit()
                return True
            if s.get(Lease, LEASE) is not None:
                return False
            s.add(Lease(name=LEASE, holder=self.holder, expires_at=exp))
            try:
                s.commit()
                return True
            except IntegrityError:
                return False

    def release(self) -> None:
        with self.sf() as s:
            s.execute(update(Lease).where(Lease.name == LEASE, Lease.holder == self.holder)
                      .values(expires_at=self.now - timedelta(seconds=1)))
            s.commit()

    # ------------------------------------------------------------------ calendar (cached; survives a brief outage)
    def sessions(self) -> list[SessionDay] | None:
        today = self.now.astimezone(ET).date()
        if self._cal and self._cal[0] == today:
            return self._cal[1]
        try:
            cal = self._sessions(*calendar_window(today))
            self._cal = (today, cal)
            return cal
        except Exception as e:  # noqa: BLE001
            log.warning("calendar_unavailable", error=str(e)[:300])
            return self._cal[1] if self._cal else None

    def _beat(self, ph: str) -> None:
        details = {**self.beat_details, "phase": ph, "error_ticks": self.error_ticks}
        try:
            beat(self.sf, "worker", details)
        except Exception as e:  # noqa: BLE001 - the file heartbeat still tells the watchdog we are alive
            log.error("heartbeat_db_failed", error=str(e)[:300])
        if self.hb_file is not None:
            self.hb_file.parent.mkdir(parents=True, exist_ok=True)
            self.hb_file.write_text(self.now.isoformat(), encoding="utf-8")

    def _run(self, name: str, key: str, fn: Callable[[], dict], ph: str) -> JobOutcome:
        """run_job with a bounded keepalive: the heartbeat stays fresh while the job works normally."""
        stop = threading.Event()
        started = time.monotonic()

        def keepalive() -> None:
            while not stop.wait(self.keepalive_seconds):
                if time.monotonic() - started > self.job_max_seconds:
                    log.error("job_over_time_limit", job=name, seconds=int(time.monotonic() - started))
                    return  # stop beating: the watchdog sees a stall and restarts the worker
                try:
                    self._beat(f"{ph}:{name}")
                except Exception as e:  # noqa: BLE001
                    log.error("keepalive_failed", error=str(e)[:300])

        t = threading.Thread(target=keepalive, name=f"keepalive-{name}", daemon=True)
        t.start()
        try:
            return run_job(self.sf, name, key, fn, now=self._now)
        finally:
            stop.set()
            t.join(timeout=5)
            self._beat(ph)

    # ------------------------------------------------------------------ tick
    def tick(self) -> TickReport:
        rep = TickReport()
        if not self._lease():
            rep.standby = True
            self._beat("standby")
            return rep
        cal = self.sessions()
        today = session_for(cal, self.now.astimezone(ET).date()) if cal is not None else None
        # Without a calendar we cannot know if the market is open: keep exits alive (the executor checks
        # its own calendar before selling) and keep ingesting; make no new decisions.
        ph = phase(self.now, today) if cal is not None else "calendar_unknown"
        rep.phase = ph
        self._beat(ph)
        for name in ORDER:
            fn = self.jobs.get(name)
            minutes = CADENCE.get(name, {}).get(ph)
            if ph == "calendar_unknown":
                minutes = {"execute": 1, "ingest": 10, "inbox": 15}.get(name)
            if fn is None or minutes is None:
                continue
            rep.outcomes.append(self._run(name, bucket_key(self.now, minutes), fn, ph))
        if self.after_close is not None and cal is not None and ph not in ("session", "opening_wait", "closing"):
            last = [x for x in cal if x.close <= self.now]
            if last:
                sd = last[-1]
                rep.outcomes.append(self._run("after_close", sd.date.isoformat(), lambda: self.after_close(sd), ph))
        if self.reports is not None and cal is not None:
            try:
                due = self.reports.due_reports(self.now, cal)
            except Exception as e:  # noqa: BLE001 - e.g. database blip; next tick tries again
                log.error("report_due_check_failed", error=str(e)[:300])
                due = []
            for kind, d in due:
                key = f"{kind}:{d.isoformat()}/{bucket_key(self.now, REPORT_RETRY_MINUTES)}"
                rep.outcomes.append(self._run("report", key, lambda kind=kind, d=d: self.reports.report(kind, d), ph))
        ran = [o for o in rep.outcomes if o.status not in ("done_before", "running_elsewhere")]
        if rep.errors:
            self.error_ticks += 1
        elif ran:
            self.error_ticks = 0
        if self.error_ticks >= self.max_error_ticks:
            raise WorkerUnhealthy(f"{self.error_ticks} consecutive ticks with failing jobs: "
                                  + "; ".join(f"{o.name}: {o.error}" for o in rep.errors)[:800])
        return rep


def recent_runs(sf: sessionmaker, since: datetime) -> list[JobRun]:
    with sf() as s:
        return list(s.scalars(select(JobRun).where(JobRun.started_at >= since).order_by(JobRun.started_at)).all())
