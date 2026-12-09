# M4: autonomous scheduler

Code: `src/anchorline/scheduler/` (plan, jobs, loop, pacing, watchdog, live_jobs, worker).

## Daily cycle (US Eastern; market days and hours only from Alpaca's calendar)

| Phase | When | Jobs (every N minutes) |
|---|---|---|
| premarket | 08:00 to open | ingest 10, signals 30 (candidates counted; entry window closed, so no LLM entry calls), inbox 5 |
| opening_wait | first 15 min | ingest 5, execute 1 (exits, protection, reconcile; entries wait), inbox 5 |
| session | open+15 to close-30 | ingest 5, inbox 5, execute 1, signals 5 |
| closing | last 30 min | execute 1 (time exits from 15:00 ET; no entries), ingest 10, inbox 5 |
| after_close | close to close+90 | execute 30 (reconcile), after_close once per session (close snapshot, day's outcomes, pacing) |
| overnight / holidays / weekends | rest | ingest 60, inbox 15; a missed after_close is caught up |

Job order in a tick: ingest, inbox, execute (exits first), signals (proposals for the next execute).

## Guarantees

- **Idempotent:** every run is a `job_runs` row keyed by job and time bucket (`2026-12-15T10:05ET/5m`). A
  finished bucket never runs again. A failed one is retried up to 3 times. A row left `running` by a
  crash is taken over after 20 minutes and marked `recovered_from_crash`.
- **No overlap:** a database lease (`leases.scheduler`), plus the Postgres advisory lock (one worker
  per database), plus the executor's own `trading` lease.
- **Restart catch-up:** trading state lives in the database and at Alpaca. The executor reconciles
  first in every cycle; overdue exits close as `time_overdue` at the next open; a missed after-close is
  run for the last session.
- **Calendar outage:** exits keep running (the executor checks its own calendar before selling); no
  new decisions are made.
- **Watchdog:** `anchorline supervise` restarts the worker on exit or a stale heartbeat file (5 min),
  with backoff, and emails REPORT_RECIPIENTS once per hour per reason. After 5 consecutive failing
  ticks, the worker exits with code 3 so it is restarted cleanly.
- **Pacing (never forcing):** the after-close summary reports completed + open trades against 20 and
  the entries per remaining day needed (the final day counts half). The score threshold is never
  lowered. Trades exit on their planned holding day (1-3 sessions from the decision, at 15:00 ET), so
  most hold 1-2 days. An entry on 18 Dec must plan a same-day exit, and everything is flattened from
  15:30 ET.

## Evidence

`anchorline job-runs --hours 24` lists every run (IST and ET), its status, attempts and summary.
The worker log goes to `var/worker.log` when started by the Windows task.
