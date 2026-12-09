# Progress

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
- Whether Benzinga article URLs open for a human without a login: unconfirmed (Benzinga returns 403 to scripts).
- Cross-source grouping: no live groups yet. It mainly links Benzinga to filings, and Benzinga needs keys. Tested with mocks.
- Database evidence is on local SQLite. Neon needs your connection string.

## M0 status (operational checks still open)
| Item | Status |
|---|---|
| M0 code, tests, migration, secret scan, private repo | Done |
| Neon connection + read-only role | Waiting on connection string |
| Alpaca paper keys | Waiting |
| Gemini key; Resend key + verified domain | Waiting (domain decision open) |
| Worker deployed | Waiting on host choice (Railway Hobby recommended) |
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
