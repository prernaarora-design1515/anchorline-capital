# Release runbook (M10)

Every step that changes an account, sends mail or publishes something is done **by the owner** (or by
Claude only after the owner's explicit yes). Nothing here places an order.
Run all commands from the repo folder as `.\.venv\Scripts\python.exe -m anchorline.cli <command>`.

## A. Before 13 Dec (submission day)

| # | Step | Command / where | Verified by |
|---|---|---|---|
| A1 | One dry-run market session (DRY_RUN=true): ingest, model, risk, recorded "would-buy" decisions, report to your own address, dashboard | `supervise` during 20:00-02:30 IST | `job-runs`, dashboard `/operator`, the report email |
| A2 | Real email test: from your school address send "Please cap each position at 5% from now on" to the system address; check how it is classified (expected: not authorised, because only the squad address is accepted) and look at its Authentication-Results in `mail-check`. Ask the squad to send one test instruction if possible | Gmail | `instructions`, `policy-history` |
| A3 | Choose the grading paper account. The current paper account already shows $100,000, 0 positions, 0 orders. If you use a new one, put its keys in `.env` | Alpaca dashboard (paper) | `release-check` account lines |
| A4 | Account settings: no margin, no shorting, no options/crypto | `configure-account` (plan) then `configure-account --apply` | `doctor` |
| A5 | Read-only DB role for the dashboard | Neon SQL editor: `scripts/create_readonly_role.sql` (choose a password there) | `check-env` (DATABASE_URL_READONLY) |
| A6 | Deploy the dashboard on Vercel Hobby with only `DATABASE_URL_READONLY` (+ optional family share). Turn off Vercel Authentication / deployment protection for production. Use the production domain, not a preview URL | Vercel | open the URL in a private window on a phone and a PC |
| A7 | Make the GitHub repo accessible to graders (public, or add them as collaborators) | GitHub settings | open the link while signed out |
| A8 | Submit the form (checklist below) | form | |

## B. 13 Dec, after submitting, before the window

| # | Step | Command | Verified by |
|---|---|---|---|
| B1 | Stop the worker | `Stop-ScheduledTask -TaskName "Anchorline Worker"` | dashboard shows worker offline |
| B2 | Reset test data (keeps sources, priors, news, inbound mail log). Refuses on/after 14 Dec and while the worker runs | `reset-test-data` (plan) then `reset-test-data --apply --confirm RESET` | counts printed; dashboard empty |
| B3 | `.env`: `ENVIRONMENT=production`, `DRY_RUN=false`, `KILL_SWITCH=false`, `REPORT_RECIPIENTS=squad_1@pg27.mesaschool.co`, `TRADING_START_DATE=2026-12-14`. Do not change `MAIL_ADDRESS` (it is coded into the grading tool) | edit `.env` | `check-env --require worker` |
| B4 | Release check: all PASS, account $100,000, zero positions, zero orders, next phases in IST | `release-check` | exit code 0 |
| B5 | `doctor` on the worker PC | `doctor` | all OK |
| B6 | Tag the release and stop auto-deploys | `git tag -a v1.0 -m "pilot release"; git push origin v1.0`; Vercel: Settings → Git → Ignored Build Step `exit 0` | Vercel shows no new deployment after a push |
| B7 | Install and start the worker task; keep the PC plugged in, awake, online 13-19 Dec | `install-worker-task.ps1`, `Start-ScheduledTask` | dashboard heartbeat "Healthy" |

Trading cannot start before 14 Dec: the executor refuses entries before `TRADING_START_DATE` and the
risk engine's entry window is closed; exits still run.

## C. Submission form checklist

| Field | Value | Verified from outside? |
|---|---|---|
| Name | yours | n/a |
| Email | your school address | n/a |
| System email address | exactly `MAIL_ADDRESS` in the production `.env` (the address that sends the report and reads instructions). Must not change after submission | `release-check` "system mailbox set"; compare by eye with the From line of a report |
| Paper API key ID | grading account key ID: paste it yourself | `release-check` reads that account |
| Paper API secret | paste it yourself; never in chat or git | |
| Vercel dashboard link | the production domain (`<project>.vercel.app`), not a preview URL, no login wall | open in a private window while signed out |
| GitHub repo link | `https://github.com/<owner>/anchorline-capital` | open while signed out (or as a grader account) |

## D. During the window (no human input)
Nothing to do. If you look: dashboard `/summary` for health. The worker emails `REPORT_RECIPIENTS`
if it restarts itself. Do not edit `.env` or the database during the window.
