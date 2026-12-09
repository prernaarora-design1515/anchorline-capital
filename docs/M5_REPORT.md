# M5: daily email report

Code: `src/anchorline/report/` (facts, render, wording, send, preview); scheduler hook in
`scheduler/plan.py::due_reports` and `scheduler/live_jobs.py`.

## When

| Report | Key | Due |
|---|---|---|
| Daily | `report:<US date>` | each trading day (Alpaca calendar) from `REPORT_TIME_ET` (08:30 ET = 19:00 IST in December, before the 09:30 open) until that day's close |
| Final wrap-up | `wrapup:2026-12-18` | from 20 minutes after the 18 Dec close (flatten and reconcile have run), caught up for 3 days |

A report covers everything since the end of the last report that was actually sent, so a day the
worker was down is included in the next report rather than lost.

## Contents (all figures from the database or the Alpaca paper account)

Account (equity, cash, return since $100,000), bought (with thesis, headline, source, publish time,
link, planned exit, stop/target), sold (prices, P&L, return, exit reason, original link), how all
completed trades turned out, open positions with planned exit and hard deadline, source trust (and
the change since the last report), policy in force (non-default values and new versions), running
cost (actual spend $0 on the free tier; paid-tier equivalent shown), and problems (failed jobs,
alerts, failing sources, failed emails, broker unavailable, unexplained positions).

Quiet day: still sent. It says why nothing was bought, from stored records only: decision skip
reasons with examples, skipped jobs and their reasons (e.g. no key), executor deferrals, or that the
decision step did not run at all.

## LLM wording, never numbers

Only the 2-4 sentence summary may be written by the model (Gemini free tier, same quota guard).
The model sees numbers, tickers and reason codes only: no headlines, theses, links or other text
that came from news or earlier model output. Its text is rejected (template used instead) if it is
over 600 characters, contains a link or address, or contains any number not present in the facts.
Every other line is rendered by code from the frozen facts.

## Exactly once

1. `reports.report_key` and `emails_out.dedup_key` are unique: one report row and one email row per day.
2. The facts and email text are frozen when created; retries send the identical text.
3. Each attempt is committed before sending. If an earlier attempt exists, the transport is asked
   first whether it already went out (Gmail: Sent folder searched for the email's fixed Message-ID;
   Resend: its Idempotency-Key). If that check fails, nothing is sent and it retries later.
4. A failed send is recorded and retried in the next 15-minute slot until the close (late, not never).
5. Recipients come only from `REPORT_RECIPIENTS`.

## Commands

```
anchorline report-preview --demo        # offline sample with a complete trade (fake broker)
anchorline report-preview --hours 24    # today's report from the real database, nothing written or sent
anchorline report-send-test [--demo]    # ONE "[TEST]" email to REPORT_RECIPIENTS (refuses the squad address)
```
