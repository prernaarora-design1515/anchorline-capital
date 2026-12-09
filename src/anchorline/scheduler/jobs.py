"""Idempotent job runs recorded in `job_runs` (unique on job_name + run_key).

- A finished key (ok / skipped) never runs again: a restart cannot repeat a bucket's work.
- A key still `running` past `stale_after` was left by a crash; it is taken over and retried.
- A failed key is retried on later ticks up to `max_attempts`, then marked `gave_up`.
Every attempt, its outcome and its details are stored, so `job_runs` shows exactly what happened.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from anchorline.db.models import JobRun
from anchorline.log import get_logger
from anchorline.timeutil import ensure_utc

log = get_logger("anchorline.jobs")
FINISHED = ("ok", "skipped", "gave_up")


class SkipJob(Exception):
    """Raise from a job to record it as skipped (e.g. no credentials yet) instead of failed."""


@dataclass
class JobOutcome:
    name: str
    key: str
    status: str  # ok | skipped | error | done_before | running_elsewhere | gave_up
    details: dict | None = None
    error: str | None = None


def run_job(sf: sessionmaker, name: str, key: str, fn: Callable[[], dict[str, Any] | None], *, now: Callable[[], datetime],
            max_attempts: int = 3, stale_after: timedelta = timedelta(minutes=20)) -> JobOutcome:
    with sf() as s:
        row = s.scalar(select(JobRun).where(JobRun.job_name == name, JobRun.run_key == key))
        attempts = int(((row.details or {}) if row else {}).get("attempts", 0))
        if row is not None:
            if row.status in FINISHED:
                return JobOutcome(name, key, "done_before")
            if row.status == "running" and ensure_utc(now()) - ensure_utc(row.started_at) < stale_after:
                return JobOutcome(name, key, "running_elsewhere")
            if attempts >= max_attempts:
                row.status, row.finished_at = "gave_up", now()
                s.commit()
                log.error("job_gave_up", job=name, key=key, attempts=attempts)
                return JobOutcome(name, key, "gave_up", error=row.error)
            recovered = row.status == "running"
            row.status, row.started_at, row.finished_at = "running", now(), None
            row.details = {**(row.details or {}), "attempts": attempts + 1, "recovered_from_crash": recovered}
        else:
            row = JobRun(job_name=name, run_key=key, started_at=now(), status="running", details={"attempts": 1})
            s.add(row)
        try:
            s.commit()
        except IntegrityError:  # another process started the same key a moment ago
            return JobOutcome(name, key, "running_elsewhere")
        row_id = row.id
    status, details, err = "ok", None, None
    try:
        details = fn() or {}
    except SkipJob as e:
        status, details = "skipped", {"reason": str(e)[:500]}
    except Exception as e:  # noqa: BLE001 - recorded; the scheduler keeps going
        status, err = "error", f"{type(e).__name__}: {str(e)[:1500]}"
        log.error("job_error", job=name, key=key, error=err)
    with sf() as s:
        row = s.get(JobRun, row_id)
        row.status, row.finished_at, row.error = status, now(), err
        row.details = {**(row.details or {}), **(details or {})}
        s.commit()
    log.info("job_run", job=name, key=key, status=status)
    return JobOutcome(name, key, status, details, err)
