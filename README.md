# Anchorline Capital: news-driven paper-trading pilot

An unattended system that reads public US market news and filings, trades an Alpaca **paper** account
($100,000), emails a daily report, obeys authenticated condition changes by email, learns which sources to
trust, and serves a read-only dashboard. Graded on what it does from 14 to 18 December 2026.
*Paper-trading learning exercise with simulated money. Not investment advice.*

Status: **built, deployed and live for the pilot window** (695 automated tests). What is live-verified,
integration-tested or only mock-tested is in [PROGRESS.md](PROGRESS.md).
[docs/SUBMISSION_READINESS.md](docs/SUBMISSION_READINESS.md) is the 10 Dec audit and go-live record.

Assessor? Start with [EVALUATION.md](EVALUATION.md) or the dashboard's `/evaluate` page.

## Architecture

```
                      public news and filings (read only)
   SEC EDGAR 8-K / Form 4 . Alpaca-Benzinga news . Fed . BLS . BEA
                                   |
 +---------------------------------v---------------------------------+
 | WORKER LOOP (GitHub Actions, self-chaining; PC as hot standby; lease)|
 |                                                                   |
 |  ingest -> rules -> Gemini triage -> Gemini decision -> RISK ENGINE -> executor -> Alpaca PAPER
 |  (dedup,   (cheap,   (free tier,     (free tier,       (pure code,    (bracket      (paper URL
 |  tickers,  no LLM)   proposes only)  proposes only)    approves,      orders,       enforced)
 |  eligible)                                             resizes or     idempotent
 |                                                        rejects)       client ids)
 |  inbox (Gmail IMAP) -> sender check -> instructions -> policy versions
 |  reports (Gmail SMTP, exactly once) . learning (trust vs SPY) . scheduler from Alpaca's calendar
 +---------------------------------+---------------------------------+
                                   | read/write (direct host)
                          Neon Postgres (free)
                                   | SELECT only (read-only role, pooled host)
 +---------------------------------v---------------------------------+
 | DASHBOARD (Vercel Hobby, FastAPI, server-rendered, no secrets)    |
 |  /operator           /family (1/14 share)  /founder               |
 +-------------------------------------------------------------------+
```

The two deployments load different settings classes (`WorkerSettings`, `WebSettings`), so the
dashboard cannot even read broker, model or mailbox secrets.

## How a trade is decided
1. **Ingest** (every 5 min in the session): each source is fetched on its own; items are timestamped in
   UTC, mapped to tickers, checked for tradability/price/liquidity, and grouped so one story from many
   sources counts once. Stale, future-dated and malformed items are stored as rejected with a reason.
2. **Rules** (no model): drop what cannot be traded (unverified or ineligible ticker, already held,
   already moved, macro-only) and keep event types with a known short-term drift (earnings, guidance,
   large insider buys, M&A, contracts). Injection-looking text is flagged and never reaches the model.
3. **Triage** (cheap Gemini model) and **decision** (stronger Gemini model): the model sees the stored
   items as quoted data and returns JSON only: buy or skip, thesis, invalidation, holding days, stop and
   target. Output is re-validated with pydantic and must cite only the items it was given.
4. **Score**: source trust x event strength x freshness x conviction x market context, against a fixed
   threshold. Benzinga-only stories need higher conviction.
5. **Risk engine** (pure code, every check recorded): mode, kill switch, entries enabled, entry window,
   linkable news, eligibility, squad bans and allow-lists, score, freshness, price, liquidity, stop and
   target sanity, daily-loss and drawdown breakers, one position per ticker, max positions and new buys
   per day, live quote present/fresh/tight, chase limit, post-trade position <= cap, post-trade cash >=
   floor. It approves, resizes down or rejects.
6. **Executor**: a marketable-limit **bracket** order (stop and target held at the broker), whole shares,
   a deterministic `client_order_id`, so a restart adopts instead of re-buying. Each cycle it reconciles
   with Alpaca, trims drift above 9.5%, and exits on stop, target, planned day, deadline, squad
   instruction or the final-day flatten.

## Risk limits and why

| Limit | Value | Why |
|---|---|---|
| Position size | target 8%, trim above 9.5%, hard cap 10% of equity | rule 4 with a buffer so price drift never crosses 10% |
| Cash floor | 10% of equity, measured on **cash** minus open buy orders | rule 5; buying power would include margin |
| Holding | at most 3 trading days counting entry day; Alpaca calendar | rule 3, strict reading |
| Final day | no entries after 12:00 ET on 18 Dec; flatten from 15:30 ET | rule 9 with time to retry a failed sell |
| Stops | broker-side stop on every position (1-10% below entry), target above it; size so a stop-out loses <= 0.75% of equity | protection survives a worker or database outage; one bad call costs little |
| Breakers | stop entries after -2% on the day or -6% from peak equity | stop digging after a bad run; exits continue |
| Positions | max 8 open, max 6 new buys a day, one per ticker, at most 25% in one sector | spread across independent stories |
| Liquidity | price >= $5, 20-day dollar volume >= $25M, NYSE/Nasdaq/AMEX/Arca/BATS, spread <= 0.50%, quote <= 60 s old | exit within 3 days at a fair price |

**Why not put everything into the hottest name.** A news edge is small and noisy, and a 3-day hold has
no time to recover from one wrong call. Ten 8% positions on independent events average out the noise;
one 100% position is a coin flip on a single story and breaks rule 4. The cap applies however
confident the model is, and the model cannot change it.

## Sources and trust

| Source | Start trust | Why |
|---|---|---|
| SEC EDGAR 8-K (incl. EX-99.1 press release) | 0.90 | the company's own legal filing |
| SEC Form 4 insider trades | 0.90 | regulatory record of what insiders did |
| Alpaca News (Benzinga) | 0.60 | secondary aggregator; must earn trust |
| Federal Reserve, BLS, BEA releases | 0.95 | official; market context only, never a ticker |

Press-release wires are excluded (their terms forbid automated access); company releases arrive through
8-K EX-99.1 instead. **Learning (M7):** after each closed trade every source behind it is judged on its
return **minus SPY** over the same holding period: right, wrong or flat. Trust is a Beta-prior average
(prior weight 20 trades), moves at most 0.05 per trade, stays in 0.20-0.97, and every change is stored
with the trade that caused it (`anchorline trust-history`).

## Email security
- Only mail **from exactly `squad_1@pg27.mesaschool.co`** whose Gmail-added (topmost `mx.google.com`)
  Authentication-Results shows **DKIM pass aligned to the From domain** and SPF not failing is read as
  an instruction. Everything else is logged as not authorised, never acted on, never answered, and
  (for privacy) stored without subject or text.
- Only the new part of a message counts: quoted history and forwarded content are never obeyed.
- The model only proposes a structured change; each change must quote text from the email, pass the
  same hard bounds as the code (no cap above 10%, no cash floor below 10%, ...), and is stored as a new
  policy version with its source email. Live trading, secrets and new recipients are refused outright.
- Replies go only to the squad address, once per email, in the same thread.

## Costs (₹0)

| Item | Plan | Cost |
|---|---|---|
| Gemini API | free tier, project without billing; own daily caps per model | $0 (dashboard shows the paid-tier equivalent) |
| Neon Postgres | free plan (100 compute-hours/month) | $0 |
| Vercel dashboard | Hobby | $0 |
| Gmail | existing account, app password | $0 |
| Alpaca | paper account, free IEX/delayed-SIP data | $0 |
| Worker ticks | GitHub Actions on the public repository (free), the student's PC as standby | $0 |

## Assumptions and known limitations
Full list: [docs/ASSUMPTIONS.md](docs/ASSUMPTIONS.md), decisions: [docs/DECISIONS.md](docs/DECISIONS.md),
review: [docs/M9_REVIEW.md](docs/M9_REVIEW.md). The main ones:
- The worker runs on GitHub Actions (free on a public repository) and does not need the student's PC.
  GitHub's cron is best effort and did not fire during the 14 Dec session, so the workflow no longer relies
  on it: each run first queues its own successor (`workflow_dispatch`), then ticks every 2 min in market
  phases and every 15 min overnight for 5.5 hours (the job limit is 6 hours). Runs chain around the clock;
  a cron every 2 hours only restarts the chain if it ever breaks. The PC is an optional hot standby through
  the same database lease. Broker-side stops protect positions between ticks, and a gap over 15 min in
  market hours is flagged on the dashboard and in the report.
- Free data: IEX quotes are thinner than the consolidated tape; bars come from delayed SIP. IEX's own bid/ask
  is often far wider than the real market, so when only that spread is too wide an entry is priced from the
  latest IEX trade (fresh, inside the IEX quote) as a limit order at that trade + 0.2%: it cannot pay more,
  and it does not fill if the real market is higher.
- Free Gemini tier: if the daily quota runs out, no new entries that day (exits never need the model).
- Same-domain Workspace mail may lack the authentication header; genuine squad mail would then fail
  closed (not obeyed) until verified with a real message.
- Neon free compute allowance (100 CU-hours a month): ticks keep the database awake in US hours and let it
  sleep between the 30-minute overnight ticks.
- Entries only 09:45-15:30 ET; news outside market hours is acted on the next session if still fresh.

## How to run

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[worker,dev]"
.\.venv\Scripts\python.exe -m anchorline.cli env-init        # then fill .env (see SETUP.md)
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m anchorline.cli migrate
.\.venv\Scripts\python.exe -m anchorline.cli doctor          # every connection; no orders
.\.venv\Scripts\python.exe -m anchorline.cli release-check   # pre-window checks + next run times in IST/ET
.\.venv\Scripts\python.exe -m anchorline.cli tick            # one tick: all due work, then exit
.\.venv\Scripts\python.exe -m anchorline.cli supervise       # PC hot standby (watchdog + worker --standby)
.\.venv\Scripts\python.exe -m anchorline.cli mark-submitted 2026-12-15   # footer: Submitted for assessment
```

In production the runner is `.github/workflows/tick.yml`: a self-chaining loop (`anchorline loop`) that ticks every 2 min in market phases and every 15 min overnight.
Its settings come from GitHub Actions secrets (`scripts/set-github-secrets.ps1` copies them from `.env`).

Always run commands as `python -m anchorline.cli ...`: Windows Smart App Control blocks the
pip-generated `anchorline.exe` launcher on this machine. The release steps are in
[docs/RELEASE.md](docs/RELEASE.md).

## Layout

```
src/anchorline/
  config.py      typed settings, paper guard (rule 1)
  db/            engine factories, SQLAlchemy models (migrations/ = Alembic)
  news/          M1 ingestion: sources, timeparse, tickers, eligibility, dedup
  signals/       M2 funnel: rules, Gemini triage/decision, market context, score, proposals
  risk/          M3 versioned policy (hard-bounded) and the pure risk engine
  execution/     M3 broker interface, Alpaca paper adapter, fake broker, executor
  scheduler/     M4 calendar phases, idempotent job runs, worker loop, watchdog
  report/        M5 daily report: facts, rendering, exactly-once send
  email/         Gmail SMTP/IMAP (Resend optional), inbox, sender check, outbox
  instructions/  M6 email instructions: quoting, interpretation, apply, process
  learning/      M7 source trust from closed trades
  web/           M8 dashboard (read-only)
  ops/           readiness, copy-db, release helpers
scripts/         read-only role SQL, secret scanner, dashboard preview, Windows task installer
app.py           Vercel entrypoint
```

## Deploy
**Database (Neon).** `migrate` as the owner on the DIRECT host. Run
[scripts/create_readonly_role.sql](scripts/create_readonly_role.sql) to create the SELECT-only
`anchorline_ro` role for the dashboard (pooled host, `NullPool`). The worker uses the direct host because
session advisory locks do not work through a transaction pooler.

**Worker.** Primary: `.github/workflows/tick.yml` on GitHub Actions. Backup: the PC, where
`scripts\windows\install-worker-task-startup.ps1` (administrator, once) registers a startup task that runs
`supervise`, which runs `worker --standby`. The standby ticks only when no runner has ticked recently (every
2 min in market phases while GitHub's schedule is silent). Keep the PC plugged in and online.

**Dashboard (Vercel).**
1. Import the repo. Vercel detects FastAPI from `app.py` and installs only the base dependencies in `pyproject.toml`.
2. Set `DATABASE_URL_READONLY` (required) and optionally `FAMILY_SHARE_NUMERATOR` / `FAMILY_SHARE_DENOMINATOR`.
   No broker, model or mailbox secret is ever set in Vercel.

## Safety
- Rule 1: the worker and `doctor` refuse to start unless the trading URL is
  `https://paper-api.alpaca.markets`, and the client is built with `paper=True`.
- Secrets live only in environment variables: `.env` is gitignored; `scripts/scan_secrets.py` runs in
  tests and the pre-commit hook (`git config core.hooksPath .githooks`); `--history` scans every commit.
- Every external call has a timeout, bounded retries and a logged outcome. Logs mask secrets.

## Credentials and operational checks

Budget is ₹0: every service runs on its free tier. **[SETUP.md](SETUP.md)** explains where to get each
credential, where it goes and how to verify it.

| Command | Needs | What it proves |
|---|---|---|
| `anchorline env-init` | nothing | Adds every variable missing from `.env` (blank or safe default); never changes existing values |
| `anchorline check-env [--require worker]` | nothing | Offline: each variable OK / missing / invalid / warning, grouped by provider; never prints values; no network |
| `anchorline doctor` | all worker credentials | Live check of every connection; places no orders |
| `anchorline alpaca-check` | Alpaca paper keys | Paper account authenticates (read-only); Alpaca/Benzinga news returns items |
| `anchorline alpaca-check --recheck` | Alpaca paper keys | Re-verifies every `unverified` stored ticker (tradable, active, exchange, price, ADV) |
| `anchorline copy-db --source sqlite:///anchorline-dev.db` | `DATABASE_URL` = Neon (after `anchorline migrate`) | Copies the M1 evidence with the same IDs, links and UTC timestamps; refuses a non-empty target |
| `anchorline mail-check [--wait 60]` | Gmail app password + `MAIL_ADDRESS` (or Resend) | Sends to the system address, reads it back, prints spf/dkim/dmarc and header names |
| `anchorline inbox-sync` | same | Stores received mail exactly once (keyed on Message-ID); run twice to show `new=0` |

Sender rule used by `inbox-sync` (`email/inbox.py`): From must be exactly one address equal to the
squad address; the verdicts must come from Gmail's topmost `mx.google.com` Authentication-Results header
(or Resend's API); DKIM must pass for the From domain; SPF must not fail. Everything else is stored as not authorised. M6 builds the command handling on top of it.

## Signals (M2)

Design: [docs/M2_PLAN.md](docs/M2_PLAN.md). M2 turns stored news into **proposals only**; it places no orders.
Funnel: deterministic rules -> batched triage (cheap Gemini model) -> market context (IEX quote, SIP or
delayed-SIP reference bar) -> decision (stronger Gemini model, strict JSON schema re-validated in code)
-> score = conviction x trust x priced-in x freshness x conflict x single-weak-source, threshold 0.55.
Every evaluated story gets exactly one `decisions` row (per ticker, story group and mode), skips included.

```
anchorline signals --demo            # offline: scripted stand-in for Gemini, fake prices, no credentials
anchorline signals                   # live mode: needs ALPACA_* and GEMINI_API_KEY; respects entry window
anchorline signals --replay-hours 24 # replay recent stored news (mode=replay; never traded)
```


## Risk and execution (M3)

Details and the reasoning for every limit: [docs/M3_RISK.md](docs/M3_RISK.md). `DRY_RUN=true` by default.

```
anchorline execute --demo           # offline: scripted model, fake prices, FAKE broker, entry to day-3 exit
anchorline execute                  # one live cycle on the PAPER account (reconcile, exits, risk, entries)
anchorline policy                   # the risk limits in force
anchorline configure-account        # read no_shorting / margin; --apply sets them (ask first)
```

## Review (M9)
`docs/M9_REVIEW.md`: every pilot rule mapped to the code that enforces it and the tests that prove it,
failure drills, a 5-day replay of 14-18 Dec with fake time (`tests/test_replay_window.py`), quota
checks and a secret scan of the whole history (`python scripts/scan_secrets.py --history`).

## Dashboard (M8)
Server-rendered, read-only, no login. `/` links to three views: `/operator` (Operator: trades with news
links, ideas not taken, positions, equity vs SPY, source trust and its history, outcomes by event,
policy changes, email log, health, cost per day), `/family` (one family's 1/14 share in plain language,
configurable), `/founder` (Founder: one screen; `/summary` still works). It reads only the database, so it still shows the last
stored data when Alpaca is down. No keys, account ids or email addresses are shown. Preview locally:
`.venv\Scripts\python.exe scripts\preview_dashboard.py` then open http://127.0.0.1:8765.

## Learning (M7)
After each close, every closed trade updates the trust of the sources that supported it, judged on its
return versus SPY. Beta prior worth 20 trades, floor 0.20, ceiling 0.97, at most 0.05 per trade, every
change stored with its trade. Lower trust lowers the decision score. Details:
[docs/M7_LEARNING.md](docs/M7_LEARNING.md). Command: `anchorline trust-history`.

## Email instructions (M6)
Only authenticated mail from `squad_1@pg27.mesaschool.co` can change conditions. Quoted and forwarded
text is never an instruction. Gemini only proposes a structured change; code validates it against the
pilot rules, stores a new policy version, brings positions into line, and replies once to the squad
address. Live trading, secrets and new recipients are always refused. Details:
[docs/M6_INSTRUCTIONS.md](docs/M6_INSTRUCTIONS.md). Commands: `anchorline instructions [--send]`,
`anchorline policy-history`.

## Daily report (M5)

Details: [docs/M5_REPORT.md](docs/M5_REPORT.md). Sent by the worker each trading day at 08:30 ET (19:00 IST),
plus a final wrap-up after the 18 Dec close. Every number comes from the database or the paper account.

```
anchorline report-preview --demo        # offline sample with a trade
anchorline report-preview --hours 24    # today's report from the real database (nothing written or sent)
anchorline report-send-test             # one [TEST] email to REPORT_RECIPIENTS
```

## Scheduler (M4)

Details: [docs/M4_SCHEDULER.md](docs/M4_SCHEDULER.md). On the PC, see SETUP.md section 5.

```
anchorline worker                   # the scheduler loop (ingest, signals, execute, inbox, after-close)
anchorline supervise                # watchdog: runs the worker, restarts it on crash/stall, emails you
anchorline job-runs --hours 24      # what it did, with IST and ET times
```

## News sources (M1)

| Key | Source | Access | Auth | Starting trust | Why |
|---|---|---|---|---|---|
| `sec_8k` | SEC EDGAR 8-K current reports, plus the EX-99 press release text | Atom `browse-edgar?action=getcurrent&type=8-K` and the filing index page | none (User-Agent with contact email required) | 0.90 | Primary filing the company makes under legal liability. Not higher, because the press release wording is the company's own. |
| `sec_form4` | SEC EDGAR Form 4 insider trades | Atom `type=4` (issuer entries) and the filing XML | none (same) | 0.90 | Primary regulatory record. |
| `alpaca_benzinga` | Alpaca News API (Benzinga) | `data.alpaca.markets/v1beta1/news` | Alpaca keys | 0.60 | Secondary aggregator; it has to earn trust through outcomes (M7). |
| `fed_press` | Federal Reserve press releases | RSS `press_all.xml` | none | 0.95 | Official. Macro only. |
| `bls_releases` | BLS jobs, CPI, PPI, JOLTS | RSS/Atom `bls.gov/feed/*.rss` | none (contact User-Agent) | 0.95 | Official. Macro only. |
| `bea_releases` | BEA GDP, PCE, trade | RSS `apps.bea.gov/rss/rss.xml` | none | 0.95 | Official. Macro only. |

**Excluded:** PR Newswire, Business Wire, GlobeNewswire and Accesswire. Their terms or robots.txt forbid automated retrieval. Company press releases come in through 8-K EX-99 instead.

**Pipeline.** Each source does the following, isolated from the others:
1. **Fetch.** Timeouts, bounded retries, and at most 5 requests a second to SEC (half the SEC limit). Detail pages are fetched only for new, fresh filings, at most 40 per run; the rest wait for the next run.
2. **Parse.** Items go into one schema: source, URL, headline, summary/body, tickers, published_at (UTC), fetched_at, event type and external ID. The raw entry is kept for audit.
3. **Reject with a stored reason.** `no_timestamp` (missing, unparseable or zone-less), `future_timestamp` (more than 10 minutes ahead), `stale` (older than 72 h) or `no_listed_ticker`.
4. **Map tickers.** SEC CIK to ticker via `company_tickers_exchange.json`. Malformed symbols are dropped.
5. **Check eligibility,** cached per symbol per day. The stock must be an active, tradable Alpaca `us_equity` on NYSE, NASDAQ, AMEX, ARCA or BATS. It must not be OTC, a warrant, unit, right or preferred share. Its last close must be at least $5 and its 20-day average dollar volume at least $25M. Without Alpaca keys a ticker is marked `unverified` and is never treated as tradable.
6. **Deduplicate.**
   - Within a source: unique on (source, external_id) and on (source, canonical URL), so re-runs insert nothing twice.
   - Across sources: an item joins a story group on the same content hash, the same SEC accession number or URL, or a shared ticker within 12 h plus a headline-word Jaccard of at least 0.6. Two distinct filings are never grouped.
   - Every item keeps its own URL.
7. **Record health.** Each fetch writes a `source_fetch_runs` row. `sources` holds last_attempt / last_ok / last_error / consecutive_failures.
