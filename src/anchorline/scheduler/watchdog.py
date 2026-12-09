"""Watchdog: keeps `anchorline worker` alive with nobody awake.

Runs the worker as a child process. Restarts it when it exits (crash, unhealthy exit code 3) or when
its heartbeat file stops updating (loop stalled, hung network call). Each restart sends ONE operator
email per hour per reason (to REPORT_RECIPIENTS only) and backs off if restarts repeat.
The heartbeat is a file, not the database, so a database outage cannot hide a stall or fake one.

On Windows it also asks the OS not to sleep while it runs (SetThreadExecutionState), which changes no
system setting and ends when the watchdog stops.
"""

from __future__ import annotations

import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from anchorline.log import get_logger

log = get_logger("anchorline.watchdog")


def keep_awake() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        return bool(ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED))
    except Exception:  # noqa: BLE001
        return False


def heartbeat_age(path: Path, now: float) -> float | None:
    try:
        return now - path.stat().st_mtime
    except FileNotFoundError:
        return None


def supervise(cmd: list[str], *, heartbeat_file: Path, notify: Callable[[str, str, str], None],
              stall_after: float = 300, start_grace: float = 180, check_every: float = 15,
              popen: Callable = subprocess.Popen, sleep: Callable[[float], None] = time.sleep,
              clock: Callable[[], float] = time.time, should_stop: Callable[[], bool] = lambda: False,
              max_backoff: float = 300) -> int:
    restarts: list[float] = []

    def start():
        log.info("watchdog_start_worker", cmd=" ".join(cmd))
        return popen(cmd), clock()

    proc, started = start()
    while not should_stop():
        keep_awake()
        sleep(check_every)
        now = clock()
        rc = proc.poll()
        age = heartbeat_age(heartbeat_file, now)
        stalled = (age is None and now - started > start_grace) or (
            age is not None and age > stall_after and now - started > start_grace)
        if rc is None and not stalled:
            continue
        reason = f"exited with code {rc}" if rc is not None else (
            "no heartbeat file" if age is None else f"heartbeat stale for {age:.0f}s")
        log.error("watchdog_restart", reason=reason)
        if rc is None:
            proc.terminate()
            try:
                proc.wait(timeout=20)
            except Exception:  # noqa: BLE001
                proc.kill()
        restarts = [t for t in restarts if now - t < 3600] + [now]
        hour = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%dT%H")
        kind = "exit" if rc is not None else "stall"
        try:
            notify(f"watchdog:{kind}:{hour}", f"worker restarted ({reason})",
                   f"The watchdog restarted the Anchorline worker at {datetime.fromtimestamp(now, timezone.utc):%Y-%m-%d %H:%M} UTC.\n"
                   f"Reason: {reason}.\nRestarts in the last hour: {len(restarts)}.\n"
                   f"Open positions keep their broker-side stop orders while the worker restarts.\n"
                   f"Check job_runs and the worker log for details.")
        except Exception as e:  # noqa: BLE001 - alerting must not stop the watchdog
            log.error("watchdog_notify_failed", error=str(e)[:300])
        sleep(min(max_backoff, 5 * 2 ** (len(restarts) - 1)))
        proc, started = start()
    proc.terminate()
    return 0
