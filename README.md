# Anchorline Capital: news-driven paper-trading pilot

An unattended system that reads public US market news and filings, trades an Alpaca **paper** account,
emails a daily report, obeys authenticated condition changes by email, learns which sources to trust,
and serves a read-only dashboard. *Paper-trading learning exercise. Not investment advice.*

Status: **M1 (news and filings ingestion)**. There is no trading logic yet.
- [PROGRESS.md](PROGRESS.md): what is built and what is still open.
- [docs/ASSUMPTIONS.md](docs/ASSUMPTIONS.md): every ambiguity in the pilot rules and the default we chose.
- [docs/DECISIONS.md](docs/DECISIONS.md): stack changes. We use Gemini instead of Anthropic, and Resend instead of Gmail.

## Architecture (M0)

```
                 +--------------------------- one repo ---------------------------+
                 |                                                                 |
  Worker (always-on host, Docker)                     Dashboard (Vercel, FastAPI)
  - paper guard, single-instance lock                 - read-only DB user, pooled host
  - heartbeat every 60 s                              - GET /health, GET /
  - doctor (no orders)                                - no broker / LLM / mail secrets
        |  read/write, DIRECT host                           |  SELECT only
        +---------------------> Postgres (hosted) <----------+
```

The two deployments use different settings classes (`WorkerSettings`, `WebSettings`), so the
dashboard cannot load broker, LLM or mailbox secrets.

## Layout

```
src/anchorline/
  config.py      typed settings, paper guard (rule 1)
  db/            engine factories, SQLAlchemy models
  broker/        Alpaca access (M0: read-only, no order methods)
  email/         Resend REST client (send, list received, retrieve received)
  doctor.py      connection checks
  scheduler/     M4 worker: calendar phases, idempotent job runs, pacing, watchdog
  report/        M5 daily report: facts from the DB/broker, rendering, LLM wording guard, exactly-once send
  web/           dashboard app
  news/          M1 ingestion: sources/, feeds, timeparse, tickers, eligibility, dedup, ingest
  signals/       M2 funnel: rules, Gemini triage/decision (free tier), market context, score, proposals
  risk/          M3 policy (versioned, hard-bounded), pure risk engine, SEC sectors
  execution/     M3 broker interface, Alpaca paper adapter, fake broker, executor
  learning/ reports/   (later milestones)
migrations/      Alembic
scripts/         read-only role SQL, secret scanner
app.py           Vercel entrypoint
Dockerfile       worker image
```

## Run locally

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[worker,dev]"
copy .env.example .env   # then fill in values
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m anchorline.cli migrate
.\.venv\Scripts\python.exe -m anchorline.cli ingest      # needs only DATABASE_URL + EDGAR_CONTACT_EMAIL
.\.venv\Scripts\python.exe -m anchorline.cli sources     # trust scores and source health
.\.venv\Scripts\python.exe -m anchorline.cli doctor
.\.venv\Scripts\python.exe -m anchorline.cli worker
```

On this Windows machine an Application Control policy blocks some native wheels and `.exe`
launchers. That is why SQLAlchemy is pinned to 2.0.x, psycopg to 3.2.x and pandas to 2.3.x, and why
commands run as `python -m ...`.

## Doctor

`anchorline doctor` checks:
- the paper guard
- the Alpaca account and account configuration
- the Alpaca clock and calendar
- Alpaca news
- the SEC EDGAR 8-K feed (with a User-Agent that includes a contact email)
- the Gemini API key and both configured models. This uses `models.get`, which makes no generation call.
- the database (connection and schema revision)
- a Resend send to the system address, then reading it back through the Receiving API. It prints the spf/dkim/dmarc verdicts.

It uses a broker wrapper with no order methods, and it exits non-zero if any check fails.

## Deploy

**Database.** Hosted Postgres (Neon proposed):
1. Run `anchorline migrate` as the owner role on the DIRECT host.
2. Run [scripts/create_readonly_role.sql](scripts/create_readonly_role.sql) to create `anchorline_ro`.
- The worker uses the direct host, because session advisory locks don't work through a transaction-mode pooler.
- The dashboard uses the `-pooler` host with `NullPool`.

**Worker.** Built from the `Dockerfile`. Railway Hobby is recommended; the host is still to be chosen, see DECISIONS.md.
1. Set the worker variables from `.env.example` in the service settings.
2. Set the restart policy to **Always**, keep **Serverless off**, and leave **Cron Schedule** empty.
- Email goes over Resend's HTTPS API, so the host needs no SMTP and no inbound port.

**Dashboard.** Vercel:
1. Import the repo. Vercel detects FastAPI from `app.py` and installs only the base dependencies in `pyproject.toml`.
2. Set `DATABASE_URL_READONLY` (required) and optionally `FAMILY_SHARE_NUMERATOR` / `FAMILY_SHARE_DENOMINATOR`.
   No broker, model or mailbox secret is ever set in Vercel.

## Safety
- Rule 1: the worker and `doctor` refuse to start unless the trading URL is
  `https://paper-api.alpaca.markets`, and the client is built with `paper=True`.
- Secrets live only in environment variables:
  - `.env` is gitignored.
  - `scripts/scan_secrets.py` runs in tests and in the pre-commit hook. Enable it with `git config core.hooksPath .githooks`; add `--history` to scan all commits.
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
Server-rendered, read-only, no login. `/` links to three views: `/operator` (Karthik: trades with news
links, ideas not taken, positions, equity vs SPY, source trust and its history, outcomes by event,
policy changes, email log, health, cost per day), `/family` (one family's 1/14 share in plain language,
configurable), `/summary` (Mr Anand: one screen). It reads only the database, so it still shows the last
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
