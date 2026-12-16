# Progress

## Hardening and evaluator readiness - 2026-12-13/14

Submission deadline moved to **16 Dec 2026** (pilot window unchanged: 14-18 Dec, US open Mon 14 Dec
20:00 IST). Hard rule: free tiers only (Neon free, Vercel Hobby, Gemini free tier, GitHub Actions).

| Step | Status |
|---|---|
| Docs: new deadline, no paid hosting | done |
| 1. Ticks + lease + GitHub Actions + PC standby | **live 14 Dec**: pushed (`workflow` scope granted), 15 Actions secrets set, manual run 49222358605 succeeded and reached Neon and Alpaca (standby, because the PC held the lease). The PC worker restarted at 11:18 IST by the old 11 Dec supervisor runs the new code but as *primary* (20 s ticks); safe under the lease, and GitHub takes over within ~3 min if the PC sleeps. A reboot restores PC-as-standby |
| 1c. Schedule gap measurement | in progress 14 Dec: no scheduled run yet in the first ~10 min after the workflow was added (GitHub can take time to start schedules) |
| 1d. Staleness alert (15 min in market hours) | done: every dashboard page, `/health`, daily report WORKER UPTIME section |
| 3. Gemini free tier | Per-model free-tier numbers are only shown inside AI Studio (needs the owner's sign-in); the public rate-limits page lists none for our models; RPD resets at midnight Pacific. Our own caps: triage 200/day, decision 100/day per model, plus a fallback model each. Live replay on 13 Dec: 30 candidates -> 3 batched triage calls (~2.7 s each). Estimated real use: under 30 calls/day. Quota hit -> new entries pause, exits unaffected, shown on the Operator page and in the report |
| 4. Freshness | snapshot job every 5 min in market hours, hourly otherwise (cause of the stale 12 Dec time: snapshots were only taken inside the trading cycle); banner shows the real snapshot time and the last worker run; ages clamped at 0; footer from `SUBMITTED_ON` / `mark-submitted` (now "Ready for assessment") |
| 4. Dashboard vs Alpaca | grading account read-only: equity $100,000, cash $100,000, 0 positions, 0 orders ever, shorting **disabled**; dashboard shows the same |
| 5. Email | schedule checked against Alpaca's calendar: daily report due 19:00 IST on 14, 15, 16, 17, 18 Dec (and catch-up until the end of the US day); wrap-up 19 Dec 02:50 IST. 92 ignored emails reviewed: 0 from squad_1 (13 from squad_2, 13 other pg27 addresses, the rest outside senders). Spoof test: genuine squad_1 accepted; 9 spoofs rejected (no header, unaligned DKIM, dkim=fail, forged non-Google header, forged pass below a real fail, spf=fail, lookalike domain, display-name trick, other squad member). **Sample report to a test address: waiting for the address** |
| 7. Final verification (14 Dec) | Vercel production redeployed from `dad4b7e` (ignored build step restored to `exit 0`); `/`, `/operator`, `/family`, `/summary`, `/evaluate`, `/health` return 200 signed out; `/health` ok, last tick 20 s old; banner shows the 11:22 IST snapshot; footer "Ready for assessment"; 375 px phone view has no sideways scroll; full test suite passes |
| 12. Faster dashboard (16 Dec) | Uncached pages took 5-7 s and /health 2.5 s: the Vercel function ran in Washington (iad1) and the Neon database is in Singapore (ap-southeast-1), so every query crossed the Pacific. `vercel.json` now pins the function to sin1 (Hobby allows any single region). Pages may be served stale for up to 5 min while re-rendering, and tabs prerender on hover (speculation rules, prefetch fallback). /health stays uncached |
| 11. Quieter squad mail (16 Dec) | Since 11 Dec the PC backup's watchdog sent 18 'worker restarted' alerts to the squad (PC sleep/wake, backup self-restarts), although the work ran on GitHub. These notices now go to the system mailbox only, marked 'PC backup:'. Daily reports, condition-change replies and unhealthy-worker alerts still go to the squad. Tests added |
| 10. Zero-trade diagnosis (16 Dec) | 14-15 Dec: about 4,100 news items read and the reports sent, but 0 trades. Cause 1: 136 of 137 candidates rejected for an IEX-only spread (median 5.2%, on names whose real spread is about 0.05%). Cause 2: Gemini decision models overloaded at the open (about 95% of calls 503/504). Fix: price from a fresh last trade inside the IEX quote when only the spread is wide (limit at last + 0.2%); third decision model, retry waits, call time budget; real clock for quote ages. 695 tests pass. Live effect to be seen from the 16 Dec session |
| 9. Independent of the PC (15 Dec) | 14 Dec session: GitHub cron never fired; the PC did all 26 ticks and stopped at 00:56 IST; 0 trades; report sent. Fix: `tick.yml` is now a self-chaining loop (`anchorline loop`): each run queues its successor, then ticks every 2 min in market phases (15 min overnight) for 5.5 h. **Live-verified 15 Dec 13:21 IST**: run 49491695857 in progress with its successor queued; its first tick (runner github-actions, not standby, no error) is in the database; `/health` ok with last runner github-actions. The first hand-over between runs (about 18:51 IST) is not yet observed |
| 8. Requirements audit (14 Dec) | Every pilot rule mapped to enforcing code and tests (risk limits bounded in the policy schema: 8% size, 9.5% trim, 10% cap, 10% cash floor, 3 sessions). release-check 13/13 PASS. Real same-domain squad mail read from the inbox (read-only) carries mx.google.com dkim=pass aligned to pg27.mesaschool.co, spf=pass, dmarc=pass, so a squad_1 instruction would authenticate (squad_1 itself not yet seen). Removed leftovers: unused Dockerfile, empty `reports` package, duplicate read-only-role SQL. Stale text fixed (worker host, deadline, `/founder`). 683 tests pass |
| 6. Evaluator material | `/evaluate` page, `EVALUATION.md`, client order IDs per trade, today line on Summary; history secret scan 0 findings; `.claude/launch.json` holds nothing sensitive |
| 2. Rehearsal | Part A done (local rehearsal database, never Neon): real ingest + real Gemini triage on live news, decisions stored with links; no candidate reached the decision stage on weekend news. Start guard: new drill test proves production cannot buy before 14 Dec 09:45 ET. **Part B (tiny DEV order, stop, sell, learning) not done: no DEV paper keys in `.env`, market closed until Mon** |

## Final audit - 2026-12-10

Independent review of the whole codebase plus fixes: see `docs/SUBMISSION_READINESS.md` (section 2).
Fixed with tests: reply-subject commands re-run (A1), trading after 18 Dec (A2), Authentication-Results
injection hardening (A3), entry day from the broker fill time (A4a), shorting setting now a release-check
FAIL (A5; the current account still has shorting **enabled**), exits override a stuck trim (A6), no raw
error text on the dashboard (A7). Accepted: GTC entry brackets (A4b). 524 tests pass.

## M10: Freeze and submit - 2026-12-10 (prepared; the account/publish steps need you)

Runbook and form checklist: `docs/RELEASE.md`. Readiness report: `docs/SUBMISSION_READINESS.md`.

| Item | Status |
|---|---|
| README: architecture diagram, how a trade is decided, limits and why, why not the hottest name, sources and trust, email security, costs, assumptions, limitations, how to run | done |
| `release-check`: paper URL, start date 14 Dec, dry run off, kill switch off, recipients = squad only, mailbox set, production, account $100k / 0 positions / 0 orders, next phases in IST/ET | **mock-tested** + **integration-tested** on the paper account (read-only): $100,000, 0 positions, 0 orders; dev settings correctly FAIL |
| `reset-test-data`: plan by default; `--apply --confirm RESET`; keeps sources (trust reset to priors), news, inbound mail log; refuses on/after 14 Dec or while the worker runs | **mock-tested**; plan run on Neon (nothing to delete yet); **not applied** |
| Trading cannot start before 14 Dec | enforced by `TRADING_START_DATE` + risk window (tests from M3) |
| Switch to grading account, recipients to squad, DRY_RUN=false, ENVIRONMENT=production | **needs you** (docs/RELEASE.md B3) |
| `doctor` on production, tag `v1.0`, stop Vercel auto-deploy | **needs you** (B5-B6) |
| Verified from outside (Vercel link signed out, GitHub link signed out) | **not done**: dashboard not deployed, repo is private |

## M9: Adversarial review - 2026-12-10 (mock-tested; two high findings need you)

Full report: `docs/M9_REVIEW.md` (requirement table, drills, replay, limits, secrets, findings).

| Item | Status |
|---|---|
| Requirement -> enforcement -> test table for rules 1-10 and safety rules | done |
| Compare dry-run records (Alpaca / DB / email / dashboard) | **not possible**: the worker has never run a session (finding H1) |
| Failure drills: crash mid-order, Gemini/Alpaca/EDGAR/DB/email down, duplicate scheduler, spend cap, halt, -30% gap, kill switch, injection | **mock-tested** (4 new drill tests; the rest already existed) |
| 5-day replay with fake time and a mid-week squad email; no rule broken; ends flat | **mock-tested**, 3 seeds, 13-20 completed trades each |
| Quotas and free-tier limits to 19 Dec | checked; Neon compute-hours is the tight one (M2) |
| Secret scan of the tree and every commit | **0 findings** |
| H2 single-ticker "stop trading X" paused all buying | **fixed** + 7 tests |
| H3 Windows auto-start used the blocked `anchorline.exe` | **fixed** + test |
| H1 no live dry-run session yet | **open: needs your approval** |
| H4 real squad email not yet seen (auth header risk) | **open: needs one real email** |

Done-when ("no high-severity finding open") is **not met** until H1 and H4 are done.

## M8: Dashboard - 2026-12-10 (mock-tested; previewed locally on the real Neon data; Vercel deploy needs approval)

| Item | Status |
|---|---|
| Landing page without login linking to all three views; read-only (GET only) | **mock-tested**; **previewed locally** against Neon |
| Operator view: trades + reasons + clickable news links, entry/exit/P&L, ideas not taken, positions, cash, equity vs SPY (inline SVG), source trust + history, outcomes by event, policy changes, email log, health, cost per day | **mock-tested** (populated DB) |
| Family view: 1/14 share (configurable, stated on screen), plain language, no other family's data, no internal costs | **mock-tested** (maths checked) |
| Summary view for Mr Anand: value, return, today's change, positions, trades completed, health | **mock-tested** |
| Paper-trading / not-advice label and "last updated" on every page | **mock-tested** |
| Phone layout | **checked** in the browser at 375x812 (local preview) |
| Empty states; last stored data when Alpaca is down (reads only the DB); DB down -> friendly 503 without details | **mock-tested** |
| No keys, account ids or email addresses exposed (outside senders collapsed to a count) | **mock-tested** on every page |
| Serverless DB limits: NullPool on Neon's pooled host, no prepared statements; CDN caches pages 30 s | configured; not load-tested |
| SPY price recorded on each portfolio snapshot for the curve | **mock-tested** wiring |
| Read-only database role for Vercel (`scripts/create_readonly_role.sql`) | **needs your approval** (creates a database login) |
| Deploy to Vercel (Hobby, free) and verify on the public URL in a private window, desktop and mobile; figures match Alpaca | **needs your approval** (publishes a public site); not done |

Evidence: `pytest` 25 new tests in `tests/test_dashboard.py`; local preview of `/`, `/operator`, `/family` on Neon data.

## M7: Learning from outcomes - 2026-12-10 (mock-tested; runs on real trades once any close)

Design: [docs/M7_LEARNING.md](docs/M7_LEARNING.md).

| Item | Status |
|---|---|
| Return measured against SPY over the same holding period (raw return fallback, noted) | **mock-tested** |
| Beta-prior update: prior worth 20 trades, floor 0.20, ceiling 0.97, at most 0.05 per update, credit split between sources | **mock-tested** |
| Repeated losses lower a source's trust and block a trade that passed before | **mock-tested** (12 losses: SEC 8-K below 0.7, score 0.59 -> 0.41 under the 0.55 threshold) |
| Before/after stored with the causing trade; each trade learned once | **mock-tested**; migration 0007 (`trust_updates`) **applied to Neon** |
| Outcomes by event type recorded and shown (daily report, `trust-history`), never auto-tuning limits | **mock-tested** |
| Runs automatically after each close (scheduler `after_close` job) | **mock-tested** wiring; **not live-verified**: no real trades have closed yet (orders need your approval) |

Evidence: `pytest` 461 passed (7 new in `tests/test_learning.py`); `anchorline db-check`: revision 0007.

## M6: Email instructions - 2026-12-10 (mock-tested; integration-tested on the real inbox; live end-to-end blocked)

Design: [docs/M6_INSTRUCTIONS.md](docs/M6_INSTRUCTIONS.md).

| Item | Status |
|---|---|
| Exactly once per Message-ID; claim + policy + actions + reply in one transaction | **mock-tested** (duplicate delivery, restart, second run) |
| Authentication before reading: exact From + Gmail DKIM/SPF verdict; spoof, display-name, look-alike, other @pg27 rejected | **mock-tested**; **integration-tested**: all 38 real emails in the system inbox classed not_authorised, none acted on, none answered |
| Quoted and forwarded text never treated as an instruction (also when a model proposes it) | **mock-tested** |
| Classification: condition change / question / not authorised / irrelevant (+ stale) | **mock-tested** |
| Validated, versioned policy diff; later change overrides earlier; full history | **mock-tested**; `anchorline policy-history` |
| Fields: cap, size, cash floor, holding period, trade limits, ticker/sector bans and allow-lists, pause/resume, sell one/all, source bans and trust caps, report time and sections, standing instructions | **mock-tested** |
| Out-of-bounds requests refused and explained (e.g. cap 15%); cautious readings stated | **mock-tested** |
| Never allowed: live trading, secrets, new recipients | **mock-tested** (fixed rules, independent of the model) |
| Positions brought into compliance (bans, allow-lists, shorter holding, sell orders; keep-existing option) | **mock-tested** (executor `_policy_exit`, risk-engine checks) |
| Reply to the squad address only, once, threaded; failed send retried without re-applying | **mock-tested** |
| Unauthorised and stale mail listed in the next daily report | **mock-tested** |
| Migration 0006 (`pilot_actions`) | **applied to Neon** (revision 0006) |
| One real end-to-end test through the mailbox | **blocked**: needs one email from `squad_1@pg27.mesaschool.co` (or another @pg27 account) to the system address. Also needed to confirm that same-domain Workspace mail carries an Authentication-Results header; if it does not, genuine squad mail is rejected (fails closed) and the system address would have to move to a personal Gmail before submission |
| Gemini reading real instructions | **not live-verified** (no real squad email yet); fake model in tests |

Evidence: `pytest` 454 passed (31 new in `tests/test_instructions.py`, 14+ distinct emails);
`anchorline instructions --no-model` on Neon: `seen=38 not_authorised=38`, no replies queued.

## M5: Daily email report - 2026-12-09 (mock-tested; real send blocked by credentials)

Design: [docs/M5_REPORT.md](docs/M5_REPORT.md).

| Item | Status |
|---|---|
| Report content from the database and broker only (account, bought/sold with reasons and links, outcomes, open positions and exit dates, trust changes, policy, cost, problems) | **mock-tested** |
| Quiet-day version explains why from stored skip reasons / skipped jobs | **mock-tested**; also rendered from the real Neon data (read-only preview) |
| LLM writes only the summary; numbers checked against facts; template fallback; model never sees news text | **mock-tested** (fake model) |
| Exactly one per day: unique keys, frozen text, attempt recorded before send, Gmail Sent-folder check before any resend | **mock-tested** |
| Retry on failure, late rather than never (15-minute slots until the close) | **mock-tested** through the scheduler |
| Final wrap-up after the 18 Dec close | **mock-tested** (due-time rules) |
| Migration 0005 (`reports` table) | tested up/down/up on a temporary SQLite DB; **applied to Neon** 2026-12-09 |
| Real sample at a test address | credentials set and Gmail **live-verified** (`mail-check` round trip, 2026-12-10); sample not sent yet (sending needs your OK: `anchorline report-send-test --demo`) |
| Paid-only items | none |

Evidence: `pytest` 421 passed; `anchorline report-preview --demo` and `--hours 72` (Neon, read-only:
row counts unchanged before/after). Fixed: trades store `return_pct` as a fraction; the report shows percent.

## M4: Autonomous scheduler - 2026-12-09 (mock-tested; deployment blocked by credentials)

Design: [docs/M4_SCHEDULER.md](docs/M4_SCHEDULER.md).

| Item | Status |
|---|---|
| Calendar-driven phases (premarket, opening wait, session, closing, after close, overnight/holidays) | **mock-tested** |
| Jobs idempotent per time bucket, recorded in `job_runs` (attempts, errors, summary), retry then give up | **mock-tested** |
| Crash left a job `running` -> taken over and marked `recovered_from_crash` | **mock-tested** |
| No overlap: scheduler lease (second worker stands by) + advisory lock + trading lease | **mock-tested** (SQLite); the advisory lock is Postgres-only, **blocked by credentials** (Neon) |
| Restart catch-up: overdue exit closed at next open (`time_overdue`); missed after-close caught up | **mock-tested** with the fake broker |
| Calendar outage: exits keep running, no new decisions | **mock-tested** |
| Planned holding (1-3 sessions) exits; final-day entries must exit same day | **mock-tested** |
| Pacing report towards 20 trades; never lowers the threshold or forces trades | **mock-tested** |
| Watchdog: restart on crash / stalled heartbeat, backoff, operator email once per hour | **mock-tested** (fake processes, and real child processes) |
| Worker exits (code 3) after repeated failing ticks, operator emailed | **mock-tested** |
| Windows auto-start task + keep-awake | script written (`scripts/windows/install-worker-task.ps1`), **not run**: it registers a task on your PC, so you run it |
| Deploy and run against the development account tonight; survive a forced restart | **blocked by credentials** (Alpaca paper keys, Gemini key, Neon DIRECT URL, Gmail app password, REPORT_RECIPIENTS) |
| Paid-only items | none (the worker runs on your PC) |

Evidence: `pytest` 384 passed; secret scan 0 findings. Also fixed: the live `signals` command used the
UTC date to find today's session (wrong between 19:00 and 24:00 ET) and a hard-coded final day; it now
uses the US Eastern date and the policy's final day.

## M3: Risk engine and execution - 2026-12-09 (mock-tested; live blocked by credentials)

Design and the reasoning behind each limit: [docs/M3_RISK.md](docs/M3_RISK.md). No live order has been placed.

| Item | Status |
|---|---|
| Migration `0004` (risk result on decisions, trade protection fields, alerts, leases, sectors) | **mock-tested**: up/down/up on a copy of the dev DB, applied to the dev DB (530 news items intact), Postgres SQL rendered offline. Neon **blocked by credentials** |
| Versioned risk policy with hard bounds (no email can loosen pilot rules) | **mock-tested** |
| Risk engine: 8% target, 10% cap, 10% cash floor on cash minus open buys, max positions, buys/day, sector 25%, risk 0.75%/trade, price/liquidity, spread, quote age, chase, proposal age, one position per ticker, daily-loss and drawdown breakers, kill switch, entry window, final-day cutoff | **mock-tested** (pure function, every check recorded with value and limit) |
| Bracket entry (whole shares, marketable limit, stop at the broker), deterministic ids | **mock-tested** (fake broker); live **blocked by credentials** |
| Two proposals together, restart mid-order, lost submit, duplicate id, lease between two workers | **mock-tested** |
| Partial fill -> OCO protection, unfilled entry cancel, broker reject, halted exit retry + alert | **mock-tested**; OCO shape unverified live |
| Exits: stop, target, 3rd session (calendar, holidays), final-day flatten, cancel-then-sell, trim above 9.5% | **mock-tested** |
| Reconcile: unexplained position alert + close (or alert only), broker-flat trade closed from fills | **mock-tested** |
| Dry run, kill switch (exits still run), replay proposals never traded | **mock-tested** |
| Sector from SEC SIC code | **mock-tested** (httpx mock); live SEC call works without keys but not yet run |
| `anchorline execute --demo` (scripted model + fake broker, entry to day-3 exit) | **mock-tested** |
| `anchorline execute` live, `configure-account --apply` | **blocked by credentials**; `--apply` also needs your approval (account setting change) |
| One small order in the development account, then close it (M3 "done when") | **blocked by credentials and your approval** |
| Paid-only items | none |

Evidence: `pytest` 349 passed; secret scan 0 findings. A bug found while testing and fixed: closing an
unexplained position did not cancel the live legs of an already-filled bracket, so the broker would have
refused the sell every cycle. Open orders are now listed flat (legs included) and cancelled first.

## M2: Signal and decision engine - 2026-12-09 (mock-tested; live blocked by credentials)

Plan approved ("Approve, start M2") with the defaults in docs/M2_PLAN.md. M2 only proposes; no order code
exists in `signals/` (a test enforces that).

| Item | Status |
|---|---|
| Migration `0003` (signal_runs, decision fields, unique candidate key, llm_usage detail) | **mock-tested** (SQLite upgrade on dev DB, Postgres SQL rendered offline); Neon **blocked by credentials** |
| Stage 0 rules: eligibility, 4 h freshness, tradeable events, insider >= $100k, recent negative 8-K blocks, injection-only stories, held / open buy | **mock-tested** |
| Stage 1 triage, batched 10 per call, free model + free fallback | **mock-tested** (fake Gemini); live **blocked by credentials** (GEMINI_API_KEY) |
| Stage 2 market context: IEX quote; SIP -> delayed_sip -> IEX reference bar; stale quote / wide spread / crossed quote skips | **mock-tested** (httpx mock); live **blocked by credentials** (Alpaca keys). `delayed_sip` and `sort=desc` on the free plan are unconfirmed until a live call |
| Stage 3 decision: strict schema, ids and ticker must come from the input, conflicts must be addressed, one retry on invalid output then rejected and stored | **mock-tested**; live **blocked by credentials** |
| Score formula and the four worked examples in the plan | **mock-tested** |
| Prompt-injection defences (detector, untrusted text only inside JSON data, foreign ticker rejected, flagged-only support skipped) | **mock-tested** |
| Free-tier quota guard: per-model RPM/RPD caps, daily-quota 429 -> fallback model, all blocked -> deferred (not stored), exits unaffected | **mock-tested**; actual free limits must be read from AI Studio by the student |
| Idempotency: rerun never re-decides a story; DB unique key catches races | **mock-tested** |
| `anchorline signals --demo` offline demo (scripted stand-in, not AI) | **mock-tested**: 1 proposal, priced-in skip, weak-source skip, injection skip, ineligible, non-tradeable event, negative triage |
| `anchorline signals` / `--replay-hours` live | **blocked by credentials**: prints exactly which keys are missing, never their values |
| Paid-only items | none needed: every M2 call uses free-tier Gemini models and the free Alpaca data plan |

Evidence: `pytest` 256 passed; `scripts/scan_secrets.py` 0 findings; `anchorline check-env` shows a new
`signals` component (not ready until Alpaca + Gemini keys are set). Fixed along the way: a blank `KEY=`
line in `.env` no longer counts as a set secret (`env_ignore_empty`).

## Zero-spend setup - 2026-12-09 (₹0 budget: free tiers only)

Status labels used from here on:
**[mock]** implemented and tested with fakes · **[live]** verified against the real free-tier service ·
**[blocked]** waiting for a credential · **[paid-only]** impossible without paying.

| Item | Status |
|---|---|
| Credential readiness: `check-env` (offline, never prints values, derived from `config.py`), `env-init` (fills blanks, never overwrites) | [mock] + run on the real `.env`: 13 blank/default lines added, existing 3 values untouched |
| `.env.example` grouped by provider, every name read by `config.py`, no secret values (tests enforce all three) | done |
| SETUP.md: where to get each credential, where it goes, how to verify | done |
| Gemini free tier: models confirmed "Free of charge"; `LLM_DAILY_BUDGET_USD=0`; quota guard (`signals/quota.py`): per-model RPM/RPD caps, Pacific-day reset, daily-quota 429 blocks a model, billing error disables all calls, fallback model, restart-safe | [mock] (9 tests) · [blocked] live: no Gemini key |
| Gmail transport (SMTP/IMAP + app password), default `MAIL_TRANSPORT=gmail`; Resend kept | [mock] (14 tests: forged header below Gmail's ignored, other authserv ignored, unaligned DKIM rejected, look-alike domain rejected, display-name spoof, exactly-once, restart, fetch failure retried, read-only IMAP) · [blocked] live: no Gmail account yet |
| Resend sending to the squad address | [paid-only]: needs an owned domain |
| Always-on cloud worker | [paid-only] (card or billing required) → the worker runs on your PC |
| Alpaca bars: `sip` → `delayed_sip` on 403, never IEX volume | [mock] (2 tests) · [blocked] live |
| M2 plan revised for the free tier (`docs/M2_PLAN.md`) | waiting for your approval |

Tests: **179 passed**. No orders, no Gemini calls, no emails sent.


## M1 operational setup - 2026-12-09 (tooling done; live checks waiting on credentials)

**Built (no orders, no Gemini calls)**
- `anchorline alpaca-check [--recheck]`: read-only account summary, Benzinga news probe, re-check of all `unverified` tickers.
- `anchorline copy-db --source URL`: copies the SQLite evidence DB into Neon preserving IDs, foreign keys and UTC timestamps, resets Postgres sequences, refuses non-empty targets or a different migration, prints per-table counts.
- `anchorline mail-check` and `anchorline inbox-sync` (`email/inbox.py`): Resend send + Receiving API round trip, exactly-once storage keyed on Message-ID, recovery after restart, sender check that does not accept `dmarc=pass` alone or a display-name spoof.
- `docs/ASSUMPTIONS.md`: every open item labelled Requirement / Safeguard / Strategy.
- `docs/M2_PLAN.md`: M2 plan for review.

**Evidence**
- `pytest`: **137 passed** (20 new in `tests/test_ops.py`: sender spoofs and look-alikes, dkim gray/fail, spf fail, null auth, duplicate delivery, restart recovery, DB copy preserving IDs/relationships/timestamps, copy refusals, ticker re-check with a fake broker).
- Link check in the in-app browser, not logged in to any of the sites (it showed Sign in / Register):
  - SEC 8-K filing index page and SEC Form 4 filing index page from stored rows: load and show the filing.
  - BLS CPI release page: loads.
  - One Benzinga article (taken from benzinga.com, **not** a URL returned by Alpaca): full article text readable without login; only Benzinga's own "Edge" rankings are behind a subscription.
  - Not yet verified: Benzinga URLs that Alpaca actually returns (needs keys), and Benzinga Pro-only items. Until checked, Benzinga links are not described as verified.

**Waiting on credentials (nothing in `.env` yet except the EDGAR contact email and the local SQLite URL)**
| Check | Needs | Status |
|---|---|---|
| Alpaca auth, Benzinga news, ticker re-check (536 tickers `unverified`) | Alpaca paper key ID + secret | pending |
| Neon migrate + copy + no-duplicate re-ingest | Neon DIRECT connection string (read/write role) | pending |
| Resend outbound + inbound + real spf/dkim/dmarc verdicts | Resend API key, verified domain, `MAIL_ADDRESS` | pending (domain not chosen) |
| Real squad-domain auth verdicts | a mail sent from a `pg27.mesaschool.co` address to the system address | pending |
| Gemini model check | Gemini API key (paid tier) | pending |


## Stack changes - 2026-12-09
- **Gemini replaces Anthropic.**
  - `google-genai` 3.8.0 with config defaults `gemini-3.5-flash-lite` / `gemini-3.8-flash`, prices from Google's pricing page.
  - New `LLM_DAILY_BUDGET_USD` setting.
  - The doctor check uses `models.get`, which makes no generation call.
- **Resend replaces Gmail SMTP/IMAP.**
  - `email/resend_client.py` sends, and polls received mail through the Receiving API.
  - The doctor email check prints the spf/dkim/dmarc verdicts.
- Details and evidence: [docs/DECISIONS.md](docs/DECISIONS.md). ASSUMPTIONS rows 16, 18 and 21 and the CLAUDE.md stack section are updated to match.
- The squad domain's DNS, checked 2026-12-09, publishes DMARC `p=none`. So M6 requires `dkim=pass` (not `dmarc=pass`), plus `spf!=fail` and the exact From address.

## M1: News and filings ingestion (done for sources available without keys) - 2026-12-09

**Built**
- `src/anchorline/news/` has six sources: SEC 8-K (with EX-99 press release text), SEC Form 4 (insider transactions from the XML), Alpaca/Benzinga, Federal Reserve, BLS and BEA.
- One common schema, with the raw entry kept for audit.
- Timestamps are stored in UTC. A time with no zone is rejected rather than guessed.
- Items are rejected with a stored reason: `no_timestamp`, `future_timestamp`, `stale` (over 72 h) or `no_listed_ticker`.
- CIK-to-ticker mapping, and symbol validation.
- Liquidity/tradability check (Alpaca assets + SIP daily bars):
  - price >= $5, 20-day ADV >= $25M;
  - no OTC, warrants, units, rights or preferreds;
  - cached per symbol per day.
- Dedup within each source, by external ID and canonical URL, plus conservative grouping across sources.
- Per-source isolation, a health history (`source_fetch_runs`), and source health fields.
- Trust priors are seeded once. `trust_score` is never overwritten.
- Migration `0002`, additive only.
- CLI: `anchorline ingest [--source K] [--force] [--sample N]` and `anchorline sources`.
- Ingestion needs only `DATABASE_URL` and `EDGAR_CONTACT_EMAIL` (new `IngestSettings`). Alpaca keys are optional.

**Evidence (live, 2026-12-09 ~17:10 IST, local SQLite `anchorline-dev.db`; Neon not yet connected)**
- `pytest`: **117 passed**.
- Live runs:
  - 268 accepted 8-K items and 118 accepted Form 4 items.
  - 153 8-Ks carry their EX-99 press release text, fetched from the stored filing index URLs. This shows those sec.gov URLs load.
  - 26 8-Ks were rejected as `no_listed_ticker`.
  - Fed: 20 items, BLS: 48, BEA: 50. All were rejected as `stale` except BEA's 8 Dec trade release, because nothing newer than 72 h was published.
  - A plain HTTP check of a Fed URL and a BEA URL returned 200.
- **No duplicates on re-run.**
  - After the first-run backlog cleared, a forced re-run gave `new=0`, with 294 + 114 duplicates skipped.
  - SQL shows 0 repeated (source, external_id) and 0 repeated (source, canonical_url).
- **Failure isolation.** With the Fed feed pointed at a missing URL, Fed failed with HTTP 404. SEC, BLS and BEA still ran. The failure was recorded in `source_fetch_runs`, and the next normal run reset `consecutive_failures` to 0.
- `sources` shows trust_prior/trust_score (0.90 / 0.90 / 0.60 / 0.95 / 0.95 / 0.95) and last_ok per source.
- Orders placed: 0. Gemini calls: 0.

**Bugs found by the live run and fixed (each has a test)**
1. Filings past the per-run detail cap were stored without details, and would never be re-fetched. They are now deferred, unstored, to the next run.
2. Separate Form 4s by different officers of one company were grouped as one story. Now two regulatory filings are never grouped by headline similarity.
3. EDGAR paging stopped at the first already-stored filing, so deferred filings were never reached. It now always reads up to 3 pages.

**Not yet verified / needs credentials**
- Alpaca news and the eligibility check have so far run only in mocked tests; they need Alpaca paper keys. All 536 stored tickers are `unverified` until then.
- Whether Benzinga article URLs open for a human without a login: one benzinga.com article was readable without login in a browser (see M1 operational setup); Alpaca-returned URLs still unchecked.
- Cross-source grouping: no live groups yet. It mainly links Benzinga to filings, and Benzinga needs keys. Tested with mocks.
- Database evidence is on local SQLite. Neon needs your connection string.

## M0 status (operational checks still open)
| Item | Status |
|---|---|
| M0 code, tests, migration, secret scan, private repo | Done |
| Neon connection + read-only role | Waiting on connection string |
| Alpaca paper keys | Waiting |
| Gemini key; Resend key + verified domain | Waiting (domain decision open) |
| Worker deployed | Superseded: ticks on GitHub Actions + PC standby (13 Dec); no paid host |
| Vercel `/health` showing worker heartbeat | Waiting on the above |
| Full `doctor` locally and on host | Waiting on the above |
| Q1 (18 Dec 12:00 ET entry cutoff), Q2 (auto-close unexplained positions) | Waiting on confirmation |

---

## M0: Foundations (code done, deploy pending credentials) - 2026-12-09

**Built**
- Project layout with all 12 modules; typed settings (`WorkerSettings` / `WebSettings`); `.env.example`; JSON logging with secret masking.
- Paper guard (rule 1): checked when settings load, in `build_trading_client`, and as doctor's first check. Exit code 3 on refusal.
- Schema + Alembic migration `0001` covering 12 tables: news_items, sources, decisions, orders, trades, portfolio_snapshots, emails_in, emails_out, policy_versions, llm_usage, job_runs, heartbeats.
- Read-only role SQL for the dashboard.
- `doctor` command: 9 checks; places no orders; shows email round trip and model availability.
- Worker: Postgres advisory lock (one instance only) plus a heartbeat every 60 s. Dockerfile.
- Vercel app: `/health` (JSON) and `/` landing page with the disclaimer; reads the heartbeat with the read-only user.
- Secret scanner, pre-commit hook.

**Evidence**
- `pytest`: 42 passed.
- Migration rendered as Postgres SQL (13 CREATE TABLE, including alembic_version) and applied to SQLite.
- CLI: missing config gives exit 2 with field names only (no values); live URL gives exit 3 "Refusing to start".
- Secret scan: 0 findings.

**Verified against docs on 2026-12-09** (not from memory)
- alpaca-py 0.45.0 signatures: read from the installed package source.
- Alpaca news endpoint `/v1beta1/news`.
- EDGAR fair-access rules (10 req/s, User-Agent with contact email) and the Atom feed URL.
- Anthropic models `claude-haiku-5-5` ($0.10/$0.50 per MTok for prompts up to 100K tokens) and `claude-sonnet-5-5` ($2/$10).
- Vercel zero-config FastAPI.
- (Historical, superseded 13 Dec: paid hosts such as Railway are ruled out by the ₹0 rule.)
- Neon: pooler is transaction mode (no session advisory locks); read-only role via SQL.
- Gmail IMAP 993 / SMTP 587.

**Not yet verified**
- That Gmail app passwords work for IMAP/SMTP. Google's pages don't say it directly; the doctor email round trip will prove it.
- The exact Gmail `Authentication-Results` format. Needed in M6.

**Open (waiting on user)**
- Credentials: Alpaca dev paper keys, Anthropic key, system Gmail + app password, Neon project, Vercel project, GitHub repo.
- Confirm the defaults in docs/ASSUMPTIONS.md: Q1 18 Dec cutoff 12:00 ET; Q2 auto-close unexplained positions; Q3 Neon (worker host superseded: GitHub Actions ticks, ₹0).
- "Done when" not yet met: doctor on local + worker host, public Vercel /health showing the heartbeat, history secret scan before first push.

**17 Dec 2026 (IST): database recovery.** Old Neon project hit its free compute quota and was suspended.
Moved to a new free Neon project; re-recorded the four open/closed trades from Alpaca with their news;
worker (GitHub Actions) and dashboard verified on the new database. See docs/DECISIONS.md.
