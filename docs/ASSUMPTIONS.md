# Assumptions and defaults (M0, proposed — awaiting approval)

Each item: the ambiguity, then the default we will code. "Cautious" means: when unsure, do not open a position; exits always run.

## Pilot rules

| # | Ambiguity | Proposed default |
|---|---|---|
| 1 | Rule 1, paper only: what counts as "the trading base URL"? | `ALPACA_BASE_URL` must equal `https://paper-api.alpaca.markets` exactly (trailing slash and `/v2` stripped before comparing). The alpaca-py client is also built with `paper=True`. The worker and `doctor` exit non-zero before any network call if either check fails. No env var or email can override this. |
| 2 | Rule 2, "specific, linkable news event": which sources count? | A buy must reference ≥1 stored `news_items` row with an http(s) URL, a source, and a verified publish time no older than the freshness window (item 13). The URL is not fetched live at order time. |
| 3 | Rule 3, "sold within 3 trading days", with the entry day as day 1 | Deadline = the close of the 3rd Alpaca-calendar trading session, counting the entry session. Time exits start at close − 30 min. If the order is unfilled by close − 10 min, switch to a market order. Early closes come from the calendar. |
| 4 | Rule 4, 10% of portfolio equity: what is "equity"? | Alpaca `equity` at check time (not the starting $100k). Exposure = position market value plus open buy orders at their limit price. New size ≤ 8% of equity. If a position drifts above 9.5%, trim it back to 8%. |
| 5 | Rule 5, cash | Spendable = `cash` − notional of open buy orders − 10% × equity. `buying_power` is never read for sizing. A buy that would push spendable below 0 is resized down or rejected. |
| 6 | Rule 6, long only | Set the account config to `no_shorting=true` and `max_margin_multiplier=1` if the API allows it (check against current docs in M3). The code also rejects any sell larger than the held quantity, plus options, crypto and non-`us_equity` assets. |
| 7 | Rule 7, what is a "completed trade"? | A ticker's buy fill or fills plus the sells that bring it back to 0 shares. Trims do not count as separate trades. The count is a pacing target and never lowers the decision threshold. |
| 8 | Rule 8, the stored reason | Each trade row links its decision row: headline, source, URL, published_at (UTC), thesis, invalidation, planned exit date, stop and target. All are stored before the order is sent. |
| 9 | Rule 9, flat before the final close on 18 Dec | Flatten everything from 15:30 ET on 18 Dec. **Default: no new entries on 18 Dec after 12:00 ET.** Half a session still allows a same-day exit without rushing. See the open question below. |
| 10 | Rule 10, no human input; recovery | One worker process. Jobs take a Postgres advisory lock. On boot: reconcile with the broker, then run any overdue exits, then resume. |
| 11 | Grading window vs development | Before 14 Dec the system trades the development paper account. A `TRADING_START_DATE=2026-12-14` gate blocks entries before that date in production config (exits are never gated). |
| 12 | Order type and hours | Regular session only. Whole shares. Marketable limit buys (ask + small buffer). No entries in the first 15 minutes after the open or the last 30 minutes before the close. |
| 13 | Staleness | Reject items with no machine-readable publish time. Intraday entries need news published < 4 h ago. At the open, items published since the previous close are allowed. Thresholds live in config/policy. |
| 14 | Positions with no recorded reason (manual, leftover, or reconcile mismatch) | Alert by email. Close the position at the next safe moment, because keeping it would break rules 2 and 3. |
| 15 | Prices for checks | Use the latest quote from the Alpaca market-data endpoint. If the quote is missing or older than 60 s, do not enter, but still allow exits. |

## Email and safety

| # | Ambiguity | Proposed default |
|---|---|---|
| 16 | "Authenticated" email from the squad address | The From addr-spec must exactly equal `squad_1@pg27.mesaschool.co` **and** Resend's `authentication` verdicts (from the receiving server, not forgeable headers) must show `dkim=pass` (Resend reports `pass` only when the signing domain matches From), `spf` not `fail`, and must not be null. `dmarc=pass` is NOT required: the squad domain publishes DMARC `p=none`, which Resend reports as `gray` even for genuine mail (DNS checked 2026-12-09). A live test in M6 confirms the real verdicts and whether the address is a group that rewrites From. *(Updated 2026-12-09, see DECISIONS.md.)* |
| 17 | Report recipients | A fixed allow-list from env. In development it is a test address. At M10 it becomes the squad address only. No email can add a recipient. |
| 18 | The system mailbox | One address on a domain verified in Resend, used both to send (Resend API) and to receive (Resend Receiving, polled). The address is frozen at submission. *(Updated 2026-12-09: was Gmail SMTP/IMAP.)* |

## Infra

| # | Ambiguity | Proposed default |
|---|---|---|
| 19 | Database | Hosted Postgres with a pooled endpoint, which serverless needs. Two roles: `anchorline_app` (read/write, worker only) and `anchorline_ro` (SELECT only, Vercel only). |
| 20 | Tests without Docker (not installed locally) | Unit tests use fakes plus SQLite where the SQL is portable. Postgres-specific tests run against a separate dev database or branch when `TEST_DATABASE_URL` is set. |
| 21 | Model IDs and prices | Kept in config. Gemini defaults `gemini-3.5-flash-lite` (triage) and `gemini-3.8-flash` (decision) with prices from Google's pricing page on 2026-12-09; M2 re-checks them before first use. *(Updated 2026-12-09: was Anthropic.)* |
| 22 | Time | Stored as UTC `timestamptz`. Shown in IST and ET. Market days and hours come from Alpaca `/v2/clock` and `/v2/calendar` only. |

## Open questions for you
- **Q1 (item 9):** Entry cutoff on 18 Dec. Is 12:00 ET OK, or none at all that day (stricter, fewer trades)?
- **Q2 (item 14):** Should unexplained positions be closed automatically, or only alerted?
- **Q3:** Which worker host and Postgres provider (see the M0 plan)?

---

## Classification of every open item (added 2026-12-09, after M1)

Three labels, so nothing optional is silently treated as mandatory:
- **Requirement**: written in the pilot rules or the submission form (CLAUDE.md). Not negotiable; only the *interpretation* may need your approval.
- **Safeguard**: engineering protection we add so a requirement cannot be broken by a bug, crash or bad data. Can be relaxed, but relaxing it adds risk.
- **Strategy**: a trading choice. Changeable any time through config/policy; none is implied by the rules.

| Item | Label | Current default | Configurable via (names for M3+ items are planned, not built yet) | Needs your decision? |
|---|---|---|---|---|
| Paper URL guard (#1) | Requirement (rule 1) | exact `paper-api` URL + `paper=True` | no (hard-coded) | no |
| Linkable news per buy (#2) | Requirement (rule 2) | ≥1 stored item with URL + verified time | no | no |
| 3-day exit, entry day = day 1 (#3) | Requirement (rule 3), strict reading | close of 3rd Alpaca session | no | confirm the strict reading |
| 10% cap, 8% sizing, trim > 9.5% (#4) | Requirement (rule 4) | as stated | no | no |
| 10% cash floor, cash not buying power (#5) | Requirement (rule 5) | as stated | no | no |
| Long only + account no-shorting config (#6) | Requirement (rule 6) + safeguard (account config) | as stated | no | no |
| 20 completed trades, never forced (#7) | Requirement (rule 7) | pacing target only, never lowers the threshold | no | no |
| Stored reason (#8) | Requirement (rule 8) | as stated | no | no |
| **Q1: no entries after 12:00 ET on 18 Dec** (#9) | Safeguard for rule 9 | 12:00 ET cutoff, flatten from 15:30 ET | policy `final_day_entry_cutoff_et` / `final_day_flatten_et` (built M3) | **yes**: 12:00 ET, or no entries at all on 18 Dec |
| Crash recovery, advisory lock (#10) | Requirement (rule 10) | as stated | no | no |
| `TRADING_START_DATE` gate (#11) | Safeguard | 2026-12-14 in production | env | no |
| No entries first 15 / last 30 min (#12) | Strategy | on | policy | optional |
| Marketable limit orders, whole shares (#12) | Safeguard | on | no | no |
| 4 h entry freshness (#13) | Strategy | 4 h intraday; since prior close at the open | policy | optional |
| **Q2: auto-close positions with no stored reason** (#14) | Safeguard for rules 2 and 3 | close at next safe moment + alert | policy `close_unexplained_positions` (built M3) | **yes**: auto-close, or alert only |
| Stale quote > 60 s blocks entry (#15) | Safeguard | on | policy | no |
| Sender auth rule: exact From + `dkim=pass` aligned to the From domain + `spf≠fail`; verdicts from Gmail's topmost `mx.google.com` Authentication-Results (or Resend's); DMARC not required (#16) | Requirement interpretation ("authenticated email") | as stated | no | **yes**: confirm that `dmarc=gray` (domain policy `p=none`) is acceptable when DKIM passes |
| Fixed recipient allow-list (#17) | Requirement (no email can add recipients) | env list | env only | no |
| **System mail address** (#18) | Requirement (one address that sends and reads; frozen at submission) | a new dedicated Gmail account (₹0); Resend needs a paid domain | env | **yes, blocking M5/M6**: create the Gmail account and app password |
| **Q3: worker host** | Safeguard (rule 10, always-on) | your own PC (₹0; every free cloud host needs a card or sleeps) | deploy | **yes**: confirm the PC can stay on 20:00-02:30 IST, 14-18 Dec |
| Postgres = existing Neon project, two roles (#19) | Safeguard (dashboard read-only) | as stated | env | no (needs connection strings) |
| Ingest freshness window 72 h | Safeguard (storage hygiene) | 72 h | `INGEST_MAX_AGE_HOURS` | no |
| Price ≥ $5 | Strategy (provisional) | $5 | `MIN_PRICE_USD` | optional |
| 20-day ADV ≥ $25M | Strategy (provisional) | $25M | `MIN_ADV20_USD` | optional |
| Exchange-listed only, no OTC / warrants / units | Safeguard (liquidity, exit within 3 days) | on | code list | optional |
| Source trust priors (SEC 0.90, Fed/BLS/BEA 0.95, Benzinga 0.60) | Strategy | as stated | `sources` table; M7 learns `trust_score` | optional |
| Gemini free tier only | Safeguard (₹0 budget) | `LLM_DAILY_BUDGET_USD=0`; per-model request caps; fallback model; quota exhausted stops entries, never exits | `GEMINI_*_RPM/RPD` | set caps from AI Studio |
| M2 score threshold and weights | Strategy | see `docs/M2_PLAN.md` | policy | **yes**, with the M2 plan |
| One open position per ticker, no adding | Safeguard (rule 4 and trade counting) | on | policy | optional |

Nothing labelled **Strategy** is enforced as if it were a pilot rule: each one lives in config or the policy table, and the daily report will print the active values.
