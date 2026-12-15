# Setup: credentials and free-tier services

**Budget: ₹0.** Every service here is used on its free tier. Nothing in this project needs a
credit card, a paid plan, a domain or billing activation. If a step ever asks for payment, stop:
that is not part of this setup.

Paper trading only. The code refuses to start unless the Alpaca URL is the paper URL, and no email,
setting or command can switch it to a live account.

## 0. Quick start

```powershell
.\.venv\Scripts\python.exe -m anchorline.cli env-init     # adds any missing variable to .env as a blank line
# fill in the blanks in .env (never paste secrets into chat, never commit .env)
.\.venv\Scripts\python.exe -m anchorline.cli check-env    # offline: missing / invalid / OK, never prints values
.\.venv\Scripts\python.exe -m anchorline.cli doctor       # live: proves each credential works, places no orders
```

`check-env --require worker` (or `ingest`, `mail`, `dashboard`) exits 1 until that component is ready.

| Group | Variables you fill in | Needed for |
|---|---|---|
| Gemini | `GEMINI_API_KEY` | AI triage and decisions (M2) |
| Alpaca | `ALPACA_API_KEY_ID`, `ALPACA_API_SECRET_KEY` | news, eligibility, prices, paper orders |
| Neon | `DATABASE_URL` (worker), `DATABASE_URL_READONLY` (dashboard only) | storage |
| Email | `MAIL_ADDRESS`, `GMAIL_APP_PASSWORD`, `REPORT_RECIPIENTS` | daily report and email commands |
| Application | `EDGAR_CONTACT_EMAIL` | SEC filings (already set) |
| Worker and deployment | `ENVIRONMENT`, `DRY_RUN`, `KILL_SWITCH`, `TRADING_START_DATE` | safe defaults already set |

Optional variables (model IDs, quota caps, filters, hosts, timeouts) are listed, commented out with
their defaults, in `.env.example`.

## 1. Gemini (Google AI Studio, free tier)

1. Sign in at https://aistudio.google.com with a Google account. Google's terms require the key owner
   to be **18 or older**.
2. Create an API key in a **new project**. Do **not** link a billing account to that project.
   In AI Studio's Projects page the project's "Billing Tier" must show **Free**. Upgrading to paid
   requires linking billing and prepaying, so a project without billing cannot be charged.
3. Put the key in `.env` as `GEMINI_API_KEY`. Keep `LLM_DAILY_BUDGET_USD=0` (free tier only).
4. Open the rate-limit page for your project in AI Studio and note the free limits for
   `gemini-3.5-flash-lite`, `gemini-3.1-flash-lite`, `gemini-3.8-flash` and `gemini-3.6-flash`.
   Google publishes these only inside AI Studio. If any is lower than our caps
   (`GEMINI_TRIAGE_RPM=5`, `GEMINI_TRIAGE_RPD=200`, `GEMINI_DECISION_RPM=5`, `GEMINI_DECISION_RPD=100`),
   set the cap in `.env` to the AI Studio value.
5. Verify: `anchorline doctor` (the `gemini` line checks both models exist; it generates no text).

Free-tier facts (checked 2026-12-09): all four models are "Free of charge" on the free tier;
quotas are per project and reset at midnight Pacific (13:30 IST); free-tier prompts may be used by
Google to improve products and read by human reviewers. We only send public news text, never
secrets, emails or personal data.

What the code does when the free quota runs out: it switches to the fallback model (each model has
its own quota); when all are exhausted it skips new entries until the quota resets. Exits never use
Gemini. A billing-related error disables all Gemini calls for the day.

## 2. Alpaca (free paper account)

1. Sign up at https://alpaca.markets. A paper-only account is free and starts with $100,000.
2. In the **Paper** dashboard, generate API keys. The secret is shown once: copy it into `.env`.
3. Leave `ALPACA_BASE_URL=https://paper-api.alpaca.markets`.
4. Verify: `anchorline alpaca-check` (account summary, Benzinga news probe, ticker re-check).
   Read-only: it places no orders.

Free-plan facts (docs.alpaca.markets, 2026-12-09): real-time data is IEX only (about 2.5% of US
volume); consolidated (SIP) history is available only when older than 15 minutes; 200 data calls a
minute. Whether the Benzinga news endpoint works on the free plan is **not stated in the current
docs**: `alpaca-check` will show it. If it is refused, the system still runs on SEC filings.

Deleting or recreating the paper account changes the keys, and the keys go on the submission form.
Before submitting, use the account you will submit, and do not recreate it afterwards.

## 3. Neon Postgres (your existing free project)

1. Open your existing Neon project. Do not create a new project and do not upgrade.
2. Worker connection string: the **direct** connection (connection pooling **off**; the host has no
   `-pooler`), read/write role, ending in `?sslmode=require`. Put it in `.env` as `DATABASE_URL`.
3. Create the schema and copy the M1 evidence:
   `anchorline migrate`, then `anchorline copy-db --source sqlite:///anchorline-dev.db`.
4. Dashboard role: run `scripts/create_readonly_role.sql` (SELECT-only role). Use the **pooled**
   string for that role as `DATABASE_URL_READONLY`, and set it **only** in Vercel.
5. Verify: `anchorline check-env` then `anchorline doctor` (the `database` line).

Free-plan facts (neon.com/docs, 2026-12-09): 100 compute-hours per project per month, 1 GB
storage per project, compute sleeps after 5 minutes idle and wakes on the next connection. If the
compute-hours run out the database pauses until next month, so the worker will poll the database
less often outside US market hours (built in M4) to let it sleep.

## 4. Email (Gmail, free)

Why Gmail and not Resend: Resend can send to outside addresses only from a domain you own and have
verified; without one it can only email your own Resend account. Buying a domain is excluded.
Gmail sends and receives from one address for free. The Resend code stays in the project
(`MAIL_TRANSPORT=resend`) for anyone who has a domain.

1. Choose the system's Gmail account: a new one, or your own existing personal Gmail (decided
   2026-12-09: your own account is fine). It becomes the system address on the submission form and
   must not change afterwards. If it is your own inbox: only mail from `squad_1@pg27.mesaschool.co`
   is stored in full; every other message is recorded as time + sender domain + "ignored", with no
   subject or text. The worker reads without marking anything as read.
2. Turn on **2-Step Verification** for that account (Google Account > Security).
3. Create an **app password** at https://myaccount.google.com/apppasswords. Google shows 16 characters once.
4. In `.env`: `MAIL_TRANSPORT=gmail`, `MAIL_ADDRESS=<the new Gmail address>`,
   `GMAIL_APP_PASSWORD=<the 16 characters>`, `REPORT_RECIPIENTS=<your own address for now>`.
5. Verify (if `anchorline.exe` is blocked by Windows Smart App Control, use
   `.venv\Scripts\python.exe -m anchorline.cli <command>` instead): `anchorline mail-check` (sends to itself, reads it back over IMAP), then
   `anchorline inbox-sync` twice (second run shows `new=0`).
6. Sender authentication test: from your `@pg27.mesaschool.co` address, send any email to the system
   address, then run `anchorline inbox-sync`. It shows whether Gmail's receiving server reported
   `dkim=pass` for the school domain. Commands from the squad address are accepted only when the From
   address is exactly `squad_1@pg27.mesaschool.co`, DKIM passes for that domain, SPF does not fail,
   and the verdict comes from Gmail's own topmost `Authentication-Results` header.

Notes: app passwords stop working if the account password changes. They are not available on most
school/work accounts, which is why a personal Gmail account is used. A free Gmail account can send
about 500 messages a day; we send a few.

## 5. Hosting ($0)

| Part | Where | Why |
|---|---|---|
| Dashboard | **Vercel Hobby** (free) | The submission form needs a Vercel link. Only `DATABASE_URL_READONLY` is set there. |
| Worker (scheduler, trading, email) | **GitHub Actions** ticks (free on a public repository), with **your PC as hot standby** | Every always-on cloud option we checked needs a card or billing account (Oracle, Google Cloud, Koyeb, Fly.io) or goes to sleep. A database lease means only one runner works at a time. |
| Database | Neon free | Shared by both. |

Ticks must run during the US session, 20:00-02:30 IST, every trading day from 14 to 18 Dec. The GitHub
Actions loop does not depend on GitHub's cron or on the PC; the PC is only an optional backup.

**Run the worker on the PC (M4).** Once `anchorline check-env --require worker` says ready:

1. `.venv\Scripts\anchorline migrate`
2. Register the auto-start task (once; runs as your user, no admin):
   `powershell -ExecutionPolicy Bypass -File scripts\windows\install-worker-task.ps1`
3. Start it now: `Start-ScheduledTask -TaskName "Anchorline Worker"`
4. Check it: `.venv\Scripts\anchorline job-runs --hours 2` and the log `var\worker.log`.

The task starts `anchorline supervise` at logon and restarts it if it stops. The watchdog restarts the
worker if it crashes or its heartbeat stalls, emails REPORT_RECIPIENTS (at most once per hour per reason),
and asks Windows not to sleep while it runs. It cannot survive a power cut, a forced Windows Update
reboot before you log in again, or a lid-close sleep: keep the laptop plugged in, set "When I close
the lid" to "Do nothing" (or keep it open), and pause Windows Update for 14-18 Dec. Open positions keep
their stop orders at Alpaca while the PC is down; the worker catches up on restart.

GitHub Actions is **not** reliable enough to be the worker: scheduled runs can be delayed or dropped
under load, the shortest interval is 5 minutes, and a private repo gets 2,000 free minutes a month.
It may be used only as a backup safety check, if at all.

Vercel Hobby cron runs at most once a day, so it is not used for trading.

## 6. Safety switches

| Setting | Default | Effect |
|---|---|---|
| `ALPACA_BASE_URL` | paper URL | anything else: the program refuses to start |
| `DRY_RUN` | `true` | no orders are sent, not even paper ones |
| `KILL_SWITCH` | `false` | `true`: no new positions; exits still run |
| `TRADING_START_DATE` | `2026-12-14` | no entries before this date in production |
| `LLM_DAILY_BUDGET_USD` | `0` | free tier only |

## 7. What cannot be done for free

- Resend sending to the squad address without owning a domain (so Gmail is used instead).
- An always-on cloud worker without a card or billing account (so your PC is used instead).
- Real-time consolidated (SIP) quotes: the free plan gives real-time IEX only. IEX quotes are used
  only as a sanity check, and a missing or odd quote blocks entries.
