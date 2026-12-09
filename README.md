# Anchorline Capital: news-driven paper-trading pilot

An unattended system that reads public US market news and filings, trades an Alpaca **paper** account,
emails a daily report, obeys authenticated condition changes by email, learns which sources to trust,
and serves a read-only dashboard. *Paper-trading learning exercise. Not investment advice.*

Status: **M0 (foundations)**. No trading logic yet. See [PROGRESS.md](PROGRESS.md) and
[docs/ASSUMPTIONS.md](docs/ASSUMPTIONS.md).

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
  email/         SMTP/IMAP transport
  doctor.py      connection checks
  scheduler/     worker process (M0: heartbeat)
  web/           dashboard app
  news/ signals/ risk/ execution/ learning/ reports/   (later milestones)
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
- the Anthropic API key and both configured models (no tokens spent)
- the database (connection and schema revision)
- an SMTP send to the system mailbox and an IMAP read-back

It uses a broker wrapper with no order methods, and it exits non-zero if any check fails.

## Deploy

**Database.** Hosted Postgres (Neon proposed):
1. Run `anchorline migrate` as the owner role on the DIRECT host.
2. Run [scripts/create_readonly_role.sql](scripts/create_readonly_role.sql) to create `anchorline_ro`.
- The worker uses the direct host, because session advisory locks don't work through a transaction-mode pooler.
- The dashboard uses the `-pooler` host with `NullPool`.

**Worker.** Railway Pro (proposed), built from the `Dockerfile`:
1. Set the worker variables from `.env.example` in the service settings.
2. Set the restart policy to **Always**, keep **Serverless off**, and leave **Cron Schedule** empty.
- Railway allows outbound SMTP only on the Pro plan and above.

**Dashboard.** Vercel:
1. Import the repo. Vercel detects FastAPI from `app.py` and installs only the base dependencies in `pyproject.toml`.
2. Set exactly one variable: `DATABASE_URL_READONLY`.

## Safety (M0)
- Rule 1: the worker and `doctor` refuse to start unless the trading URL is
  `https://paper-api.alpaca.markets`, and the client is built with `paper=True`.
- Secrets live only in environment variables:
  - `.env` is gitignored.
  - `scripts/scan_secrets.py` runs in tests and in the pre-commit hook. Enable it with `git config core.hooksPath .githooks`; add `--history` to scan all commits.
- Every external call has a timeout, bounded retries and a logged outcome. Logs mask secrets.
