# Progress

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
- Railway: SMTP on Pro only; restart policy Always on paid plans; config-as-code deprecated, so we use dashboard settings.
- Neon: pooler is transaction mode (no session advisory locks); read-only role via SQL.
- Gmail IMAP 993 / SMTP 587.

**Not yet verified**
- That Gmail app passwords work for IMAP/SMTP. Google's pages don't say it directly; the doctor email round trip will prove it.
- The exact Gmail `Authentication-Results` format. Needed in M6.

**Open (waiting on user)**
- Credentials: Alpaca dev paper keys, Anthropic key, system Gmail + app password, Neon project, Railway Pro, Vercel project, GitHub repo.
- Confirm the defaults in docs/ASSUMPTIONS.md: Q1 18 Dec cutoff 12:00 ET; Q2 auto-close unexplained positions; Q3 Neon + Railway Pro.
- "Done when" not yet met: doctor on local + worker host, public Vercel /health showing the heartbeat, history secret scan before first push.
