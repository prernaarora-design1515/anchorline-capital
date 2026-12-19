# Decisions log

Each entry: what changed, why, and the evidence. Checked against official docs on the date shown.

## 2026-12-09: Gemini replaces Anthropic
- SDK `google-genai` 3.8.0. Defaults (env-configurable):
  - triage `gemini-3.5-flash-lite`: $0.30 in / $2.50 out per 1M tokens
  - decision `gemini-3.8-flash`: $0.75 / $3.75 until 2026-12-31, then $1.50 / $7.50
  - Both stable, no shutdown date. Sources: aistudio.google.com/docs/models, /docs/pricing.
- Paid tier only: Google's pricing page says free-tier data is used to improve products; paid-tier data is not.
- Not used:
  - `gemini-3.1-pro-preview`: preview only.
  - `gemini-4-*`: not labelled as a tier on the models page; `gemini-4-argon` deprecated 2026-12-15.
- Spend control:
  - Our own `LLM_DAILY_BUDGET_USD`, checked in code before each call (M2). Hitting it stops entries, never exits.
  - On Google's side, a small prepaid balance. Google documents about 10 minutes of overage after it hits zero, and calls its project caps "experimental".
- SDK retries are set to 1 attempt. Our `call_with_retry` does bounded, logged retries, because GitHub issues report SDK retry bugs (python-genai #2337, #3160).
- Gemini only proposes JSON. The deterministic risk engine is still the only path to an order.

## 2026-12-09: Resend replaces Gmail SMTP/IMAP
- Sending: `POST /emails` with an `Idempotency-Key`.
- Receiving: poll `GET /emails/receiving`, then `GET /emails/receiving/{id}`. We don't use the webhook: it carries only metadata, and it would need a public endpoint on the worker or write access from Vercel.
- We call the REST API with httpx (`src/anchorline/email/resend_client.py`) rather than the `resend` SDK. The SDK keeps the key in a module global, and v2.57.0 does not type the `authentication` field.
- Sender authentication (M6): Resend's Retrieve endpoint returns `authentication.{spf,dkim,dmarc}`. These come from the receiving server, not from message headers.
  - The squad domain's DNS (checked 2026-12-09) has SPF `~all`, a DKIM key at `google._domainkey`, and DMARC `p=none`.
  - Rule: exact From address + `dkim=pass` + `spf!=fail` + authentication not null. See ASSUMPTIONS #16.
- Constraint: Resend sends to outside addresses only from a verified domain, and the free `<id>.resend.app` address can receive but not send. So the system address needs a domain we control, with Resend's sending records and an MX record. **Open: the user chooses the domain.**
- Overrides PROMPTS.md lines that mention Gmail, app passwords, SMTP, IMAP and `Authentication-Results`. The Railway SMTP note no longer applies.

## 2026-12-09: Worker host
- Without SMTP or an inbound port, Railway Pro is not needed.
- Options:
  - Railway Hobby ($5/mo including $5 usage; always-on; restart policy Always allowed on paid plans). Recommended.
  - Fly.io shared-cpu-1x 512 MB ($3.69/mo).
  - Render Starter worker ($7/mo).
- **Open: the user chooses.**

## 2026-12-09: M1 sources
Sources: SEC 8-K, SEC Form 4, Alpaca News (Benzinga), Federal Reserve, BLS and BEA.

Press-release wires (PR Newswire, Business Wire, GlobeNewswire, Accesswire) are excluded: their terms or robots.txt forbid automated retrieval. Company press releases come instead from the 8-K EX-99.1 exhibit. Details and trust priors: README "News sources".

## 2026-12-09: Zero-spend constraint (supersedes the paid parts above)
The user set a hard budget of ₹0: free tiers only, no paid plans, no domain purchase, no billing
activation. Research on official pages, 2026-12-09:

**Gemini: free tier.** `gemini-3.5-flash-lite`, `gemini-3.1-flash-lite`, `gemini-3.8-flash` and
`gemini-3.6-flash` are stable and "Free of charge" in the free column of aistudio.google.com/docs/pricing.
Free-tier RPM/RPD per model are shown only inside AI Studio (aistudio.google.com/docs/rate-limits), per
project; daily quotas reset at midnight Pacific. Paid tier = linking billing + prepaying $5
(aistudio.google.com/docs/billing). No API field says whether a call was free or paid (`serviceTier` is a
performance tier). Free-tier content may be used to improve Google's products and read by human reviewers;
key owner must be 18+ (aistudio.google.com/docs/terms).
→ `LLM_DAILY_BUDGET_USD=0`; key from a project with no billing; `signals/quota.py` enforces our own
per-model caps, handles 429 daily/per-minute and billing errors, falls back to a second free model, and
stops entries (never exits) when everything is exhausted. Only public news goes to the model.

**Email: Gmail instead of Resend.** Resend sends to external recipients only from a domain you own
(resend.com/docs/dashboard/domains/introduction); `resend.dev` sends only to the account's own address
(resend.com/docs/knowledge-base/403-error-resend-dev-domain); `<id>.resend.app` receives only. So Resend
cannot email the squad address at ₹0. Gmail app passwords still work for IMAP/SMTP with 2-Step
Verification (support.google.com/accounts/answer/185833; less-secure-apps transition page excepts app
passwords). Gmail API with a "Personal" OAuth client is a possible alternative (no 7-day token expiry,
support.google.com/cloud/answer/15549945) but needs restricted scopes to read mail; app passwords are simpler.
→ `MAIL_TRANSPORT=gmail` (new `email/gmail_client.py`). Sender rule unchanged in substance: exact From
address, DKIM pass **aligned to the From domain**, SPF not fail, verdicts only from the topmost
Authentication-Results header whose authserv-id is `mx.google.com` (added by Gmail on arrival, above any
header the sender wrote). Not yet verified live: the exact header Gmail writes for mail from the squad
domain, and whether `squad_1@` is a group that rewrites From. Resend code kept (`MAIL_TRANSPORT=resend`).

**Worker host: the student's PC.** Oracle Cloud Always Free and Google Cloud's free e2-micro need a card or
billing account; Koyeb needs a card and its free instance sleeps; Fly.io needs a card. Railway/Render paid
plans are excluded. GitHub Actions schedules can be delayed or dropped, run at most every 5 minutes, and a
private repo gets 2,000 free minutes a month, so it is not a reliable worker
(docs.github.com: events-that-trigger-workflows#schedule; billing for Actions).
Vercel Hobby (free) hosts the dashboard; its cron runs at most daily, so it is not used for trading.

**Neon: existing free project.** 100 compute-hours/month, compute sleeps after 5 minutes idle
(neon.com/docs/introduction/plans, /scale-to-zero). A worker that touches the database every minute
keeps it awake (~0.25 CU × 24 h ≈ 6 CU-h/day), so M4 will poll less often outside US market hours.

**Alpaca: free Basic plan + paper account.** Real-time data is IEX only (~2.5% of volume); SIP history only
when older than 15 minutes; 200 data calls/min (docs.alpaca.markets/docs/about-market-data-api). Benzinga
news on the free plan is not stated in current docs (verify with keys). Eligibility now tries `sip`, then
`delayed_sip`, and never uses IEX volume for the liquidity filter.


## 2026-12-13: worker runs as ticks on GitHub Actions (free), PC as hot standby

- Why: the always-on PC slept (Windows Kernel-Power sleep events 12 Dec 03:37-11:22 IST and
  13 Dec 07:06-18:44 IST), leaving the worker stale for up to 25 hours. A laptop is not a reliable host.
- Now: `anchorline tick` runs every due job once and exits. GitHub Actions runs it on a 5-minute schedule
  (free for public repositories). The PC may tick too, through the same database lease.
- Paid hosts are ruled out by a hard ₹0 rule. The Railway / Fly.io / Render notes above are historical
  only and superseded: no paid plan is to be suggested or enabled.
- Known limitation: GitHub disables scheduled workflows after 60 days without repository activity, and
  scheduled runs can be delayed under load. Measured on 13 Dec (see PROGRESS.md).

## 2026-12-15: the worker runs as a self-chaining GitHub Actions loop, independent of the PC

**Why:** on 14 Dec GitHub's cron fired only twice all day and not once during the US session; the PC did all
26 ticks and stopped at 00:56 IST. The pilot must work whether or not the student's PC is on.
**What:** `tick.yml` runs `anchorline loop` for 5.5 hours (ticks every 2 min in market phases, every 15 min
overnight so Neon can sleep). Its first step queues the next run with `workflow_dispatch`; GitHub's docs say
workflow_dispatch events created with GITHUB_TOKEN always create a run, and the concurrency group keeps one
run waiting. A cron every 2 hours only restarts the chain if it breaks; the chain stops queueing after
19 Dec. Free: GitHub-hosted runners are free for public repositories; jobs may run up to 6 hours.
**Unchanged:** the database lease (one runner at a time), idempotent jobs and orders, broker-side stops.

## 2026-12-16: price entries from the last trade when only the IEX spread is wide; a third Gemini model

**Why (14-15 Dec live data):** 0 trades. Of 137 candidates that passed the news filters and the AI triage, 136
were rejected for "wide spread": the free plan's IEX quote showed a median 5.2% spread on very liquid names
(ABBV $276.45/$291.13, AVGO, COST, EQIX), whose real spread is about 0.01-0.05%. IEX carries ~2.5% of US
volume, so its best bid/offer is often not the market's. Separately, at the US open both Flash decision models
answered 503/504 ("overloaded") to ~95% of calls; only 3 decision calls succeeded in two sessions.
**What:**
- `risk.engine.price_anchor`, used by both the signal stage and the risk engine: a fresh IEX quote within the
  0.5% spread limit is priced from the ask, as before. If only the IEX spread is too wide, the latest IEX trade
  is used when it is at most 120 s old and lies inside the IEX bid/ask. The order is a limit at that price
  + 0.2%, so it never pays more than the last real trade + 0.2%; if the real market is higher it does not fill
  and is cancelled after 5 minutes. A stale trade, a trade outside the quote, or no trade still blocks.
  Policy fields `max_trade_age_s` (120, at most 300) and `price_from_last_trade_when_wide` (on). Unchanged:
  $25M/day minimum dollar volume, $5 minimum price, 8%/10% sizing, 10% cash floor, stops, 3-session exit.
- Gemini: a third decision model (`gemini-3.1-flash-lite`, already the triage fallback, answered normally at
  the open). A 4-second wait before retrying an overloaded model, and a time budget per call (3x the timeout).
  Request caps belong to the model, so its triage and decision calls count together.
- Quote ages in live runs use the real clock (a run can take minutes); before, ages came out negative.

## 2026-12-17: database moved to a new free Neon project after the compute quota ran out
- **What happened.** At about 01:00 IST on 17 Dec the Neon Free project `anchorline-capital-db` used up its
  100 CU-hours for the month (the every-2-minute worker loop kept the compute awake around the clock). Neon
  suspends the project until the next billing period; every connection failed, so the worker and the
  dashboard stopped. Broker-side stop and target orders kept the open positions protected throughout.
- **Decision (user-approved).** No paid upgrade. A new Free project, `anchorline-2` (Singapore), created
  through the Vercel Neon integration; its own 100 CU-hours cover the rest of the pilot (~12 needed).
- **Recovery** (`scripts/recover_db_move.py`): held both worker leases; migrated; bumped id sequences to
  100000 so new `al-d<id>-entry` client order ids cannot collide with earlier ones at Alpaca; re-ingested
  72 h of news (CRTO's 8-K and HRMY's Benzinga item were fetched directly, beyond the feed's window);
  recorded the four 16 Dec entries (SYY, CRTO, HRMY, APP) as pending trades linked to their news, then let
  the normal executor adopt the fills and bracket legs from Alpaca. Thesis text notes the original AI
  thesis is in the locked database. New read-only role for the dashboard; GitHub secret and Vercel env updated.
- **Lost until next month:** history before 17 Dec in the old project (it is locked, not deleted).
- **Prevention.** (1) The new project's compute is fixed at 0.25 CU (autoscaling 0.25 to 0.25), so even
  running non-stop it uses at most 6 CU-hours a day: about 90 for the rest of December, under the 100 cap.
  The old project could scale up, which is how it burned through 100 CU-hours in about a week.
  (2) After 19 Dec (UTC) nothing ticks: the GitHub loop step skips itself and the PC `worker`/`supervise`
  commands exit at once, so the database can scale to zero. The dashboard keeps reading on demand.

## 2026-12-19: trading extended to 23 Dec at the owner's request
- The graded window was 14-18 Dec; the assessment may happen later, so the owner asked that the system keep
  trading rather than stop. All rules are unchanged except the final day: policy version 2 (origin operator)
  sets `final_day` = 23 Dec, the last full session before Christmas (24 Dec closes 13:00 ET, before the
  15:30 ET flatten; 25 Dec is a holiday). The 14-18 Dec record is untouched: 6 completed trades, all
  positions flat at the 18 Dec close, equity $101,184.19 (+1.18%).
- Workers run until 25 Dec (UTC) for the final report, then stop so the free database can sleep. The code
  default stays 18 Dec (tests and the replay use it); the live policy row is what the worker obeys.
- The PC backup task stays disabled: on 18 Dec its unstable internet left ticks half-finished while it held
  the lease. GitHub Actions runs alone.
