# Submission readiness report (2026-12-10)

> **Historical record.** Written on 10 Dec, before go-live. Every owner action in section 3 was completed
> by 14 Dec (go-live notes in the last section; shorting disabled, release-check 13/13 PASS on 14 Dec). The
> deadline later moved to 16 Dec and the worker moved to GitHub Actions ticks with the PC as standby. For the
> current state see [EVALUATION.md](../EVALUATION.md) and [PROGRESS.md](../PROGRESS.md).

**Verdict: the code is complete and tested; the system is NOT yet ready to submit.** Six owner actions
remain (section 3). Two of them are blockers for the grade: the account's shorting setting and a real
dry-run session. All of them fit before the 13 Dec deadline.

Labels: **live-verified** = observed end to end on the real service; **integration-tested** = real
service, read-only, no orders and no outgoing mail; **mock-tested** = pytest with fakes (524 tests, all passing).

## 1. What works

| Area | Evidence | Level |
|---|---|---|
| Paper-only guard (rule 1) | tests; `release-check` and `alpaca-check` on the paper account | integration-tested |
| News ingestion, 6 sources | 530 real items stored in Neon (M1) | live-verified (ingest only) |
| Gemini access | `models.get` for both models | integration-tested; no decision call made live yet |
| Signals → risk engine → executor (rules 2-9) | unit tests, failure drills, 5-day replay (3 seeds, 13-20 trades, no rule broken, ends flat) | mock-tested |
| Restart / crash recovery (rule 10) | idempotent order ids, job catch-up, watchdog real-process test | mock-tested |
| Daily report, exactly once | tests; Gmail SMTP/IMAP round trip | Gmail live-verified; report send not yet run live |
| Email instructions + sender authentication | 45 tests; 38 real outside emails all rejected and never answered | integration-tested; a real squad email not yet seen |
| Source trust learning | 7 tests | mock-tested |
| Dashboard (3 views, read-only) | 26 tests; local preview on the real Neon data, desktop + phone | mock-tested + local preview; **not deployed** |
| Release tooling | `release-check` on the real paper account: $100,000, 0 positions, 0 orders, next phases in IST | integration-tested |
| Secrets | `scan_secrets.py --history`: 0 findings over every commit | verified |

## 2. Final audit (independent review of the whole codebase)
A separate review read the trading core, email handling, scheduler, reports and dashboard without seeing my
conclusions. It found no path that opens a position without linked news, goes above 10%, breaks the cash
floor, shorts, or double-buys after a restart. It reported 7 issues at the edges; each was checked against
the code and handled with a test that fails on the old code:

| # | Severity | Finding | Outcome |
|---|---|---|---|
| A1 | High | A squad reply in a thread whose subject is "Re: Sell everything" or "Re: Pause buying" re-ran that command (the reply subject was read as new text) | **Fixed**: a Re:/Fwd: subject is never new text; 3 tests |
| A2 | Medium-high | After 18 Dec a still-running worker would open new positions; a position held past the final close was not force-sold as "final" | **Fixed**: entries refused (`pilot_ended`), anything held after the final day is sold at once; 2 tests |
| A3 | Medium | Text inside quoted strings/comments of Gmail's Authentication-Results (sender-controlled) could be read as a DKIM pass | **Fixed**: quoted strings and comments are removed before parsing; 1 test |
| A4a | Medium | Entry day (day 1) was the day the fill was *noticed*, not the day it happened, so an outage could stretch a hold to 4 sessions | **Fixed**: uses the broker's fill time; 1 test |
| A4b | Medium | Entry brackets are GTC: if the worker dies within minutes of submitting, an unfilled limit buy can fill at the next open | **Accepted**: Alpaca applies the bracket's TIF to the stop and target legs too, so "day" would drop broker-side stops every night, a worse risk. The first cycle after a restart cancels an unfilled entry older than 5 minutes |
| A5 | Medium | Paper accounts allow shorting by default, and the risk engine (rule 6) then rejects **every** entry: zero trades. The current account has shorting **enabled** | **Fixed in tooling**: `release-check` now FAILS on it; 2 tests. **Owner action 3.1** |
| A6 | Low | A trade in "trimming" skipped exit checks, so a stuck trim (halt) could block the final flatten; post-trim size came from a stale snapshot | **Fixed**; 1 test |
| A7 | Low | The public dashboard showed raw job error text (could contain a host name or an email address) | **Fixed**: only the error type is shown; 1 test |

M9 findings H2 (single-ticker "stop trading X" paused everything) and H3 (blocked auto-start launcher) were fixed earlier.

## 3. Owner actions

**Done on 10 Dec (with the owner's go-ahead):**
- 3.1 shorting disabled and margin set to 1x on the paper account (`configure-account --apply`);
  `release-check` now PASSes that line.
- 3.4 (part) Vercel project `anchorline-capital` created from the GitHub repo, production deployed at
  **https://anchorline-capital-prerna-fcb2.vercel.app** (public: Vercel Authentication only on previews).
  It answers 503 "Unavailable" until `DATABASE_URL_READONLY` is set (below).
- 3.2 dry-run session started 10 Dec 23:04 IST (see PROGRESS.md for the evidence).
- 3.5 GitHub repo made public: https://github.com/prernaarora-design1515/anchorline-capital (checked
  signed out; history secret scan 0 findings before publishing; `.env` not in the repo).
- Dry run findings fixed: signals module failed to import (now an import-every-module test), and a 503
  from the decision model now falls back to the second free model.

**Still needed:**

| # | Action | Why it matters | How |
|---|---|---|---|
| 3.1 | **Disable shorting/margin on the grading paper account** | without it every entry is rejected: zero trades | `configure-account` (shows plan) then `configure-account --apply`; check with `release-check` |
| 3.2 | **Run one dry-run market session** (DRY_RUN=true, report to your own address) | the only end-to-end proof before grading: ingest → Gemini → risk → would-buy records → report → dashboard | `supervise` between 20:00 and 02:30 IST, then `job-runs` and the dashboard |
| 3.3 | **Send one real instruction email from the squad address** (or ask a squad member) | proves the Authentication-Results header is present for same-domain mail; otherwise genuine instructions fail closed | then `instructions` and `policy-history` |
| 3.4 | Create the Neon read-only role and deploy the dashboard to Vercel (production URL, no login wall) | the form needs the Vercel link | `scripts/create_readonly_role.sql`; Vercel import with `DATABASE_URL_READONLY` |
| 3.5 | Make the GitHub repo reachable by graders | the form needs the repo link | public, or invite graders |
| 3.6 | On 13 Dec: reset test data, production settings (`DRY_RUN=false`, `ENVIRONMENT=production`, recipients = squad), `release-check` all PASS, `doctor`, tag `v1.0`, install and start the worker task | the window starts 14 Dec 20:00 IST | `docs/RELEASE.md` section B |

Also check the Neon usage page: the worker keeps the database awake (~6 compute-hours a day), so
December use so far must be under ~40 of the 100 free hours.

## 4. Known limitations (accepted)
- The worker runs on a home PC: power, sleep or network loss pauses it. Broker-side stops keep
  protecting positions and the logon task plus watchdog restart it.
- Free-tier Gemini quota: if exhausted, no new entries that day; exits never need the model.
- A keyword pause aimed at a company written in ordinary case ("stop buying Apple") pauses all buying
  when the model is down (cautious direction).
- GTC entry brackets (A4b above).
- During the window the worker's self-restart alert goes to REPORT_RECIPIENTS (the squad).

## 5. Submission form
See `docs/RELEASE.md` section C. The system address must be exactly the production `MAIL_ADDRESS` and
must not change after submitting. Paste the key ID and secret into the form yourself.

## 5. Go-live, 11 Dec 2026 (owner approved switching early)

- Windows logon task "Anchorline Worker" installed and running (watchdog + worker, `var/worker.log`).
- Email: Gmail SMTP send and IMAP read verified with a probe to the system's own address. The sender
  check was run read-only on real inbox headers: squad mail (`squad_2+g13@`, `squad_2+g14@`) carries
  `dkim=pass` aligned to `pg27.mesaschool.co`, `spf=pass`, `dmarc=pass`. Because real squad mail uses
  plus-tags, `squad_1+tag@` now counts as `squad_1@` (DKIM/SPF unchanged; other squads rejected).
  A real instruction from `squad_1` itself could not be tested (no access to that mailbox).
- Test data reset; `.env` set to production (DRY_RUN=false, reports to squad_1@ and the system mailbox,
  TRADING_START_DATE=2026-12-14). `release-check` 13/13 PASS, `doctor` 7/7 PASS, 0 orders placed.
- Entries cannot happen before 14 Dec (executor + risk window). Daily reports go to the squad from 11 Dec.
- Tagged `v1.0`; Vercel auto-deploys stopped (Ignored Build Step `exit 0`).
- Keep the PC plugged in, logged in, online and not sleeping, 14-18 Dec 20:00-02:30 IST at least.
- 11 Dec: worker task switched to run at PC startup without a login (S4U, no stored password; also at
  logon) via `scripts/windows/install-worker-task-startup.ps1`, run as administrator. On mains power:
  no sleep, no hibernate, lid close does nothing. Verified: task running in the Services session,
  dashboard health `ok`, production, not dry run.
