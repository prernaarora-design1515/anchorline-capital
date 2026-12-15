# Evaluating Anchorline Capital

A short guide for the assessor. The live version of the checklist, with current numbers, is the
dashboard's **/evaluate** page.

## What it is
An unattended system that reads public US market news and SEC filings, buys a stock only when a
specific, linkable news event supports it, sells within 3 trading days, and runs by itself on an
Alpaca **paper** account ($100,000 simulated) from 14 to 18 December 2026. It emails a daily report,
obeys condition changes from the authorised squad email, learns which sources to trust, and serves a
read-only dashboard. An AI model (Gemini, free tier) only proposes; fixed rules in code approve,
resize or reject every order.

## Requirements checklist

| # | Requirement | How it is met | Evidence |
|---|---|---|---|
| 1 | Paper account only | The worker refuses to start unless the trading URL is `https://paper-api.alpaca.markets` (checked at settings load, client build and in `doctor`) | `config.assert_paper`; `/health` |
| 2 | Each position opened on a specific, linkable news event | The risk engine rejects any order without a stored news item that has a URL and publish time | Operator view, Trades (clickable headline) |
| 3 | Sold within 3 trading days, entry day = day 1 | Deadline = close of the 3rd Alpaca-calendar session; time exits start 15:00 ET on the deadline day | Operator view: planned exit and deadline per trade |
| 4 | No stock above 10%; new positions at most 8% | Sized at 8%, trimmed above 9.5%, hard cap 10% after every order | Risk checks stored on each decision |
| 5 | Never out of cash | Cash (not buying power) minus open buy orders must stay at least 10% of equity | Summary: cash share |
| 6 | Long only | US stocks only; sells never exceed shares held; no options, crypto or margin orders | Executor code; Alpaca order history |
| 7 | Target 20 completed trades, never forced | Pacing reports progress; no rule lowers quality to hit the number | /evaluate: "N of 20" |
| 8 | Stored, checkable reason per trade | Headline, source, URL, publish time, thesis, planned exit, stop and target stored on the trade | Operator view, Trades |
| 9 | Everything closed before the final close on 18 Dec | No entries after 12:00 ET on 18 Dec; flatten from 15:30 ET, with retries | Wrap-up email; Summary |
| 10 | No human input; recovers by itself | Runs on GitHub Actions (free), independent of the student's PC: a self-chaining loop ticks every 2 min in market hours; the PC is an optional standby; database lease, idempotent jobs and orders | `/health`; WORKER UPTIME in each report |
| - | Daily email report | About 19:00 IST (08:30 ET) each trading day, quiet days included; exactly once per day | Squad inbox; Operator view, Email log |
| - | Condition changes by email | Authenticated squad mail becomes a new, bounded policy version | Operator view, Policy versions |
| - | Learns source trust | Each closed trade updates the trust of its sources versus SPY | Operator view, Source trust and Trust changes |
| - | Live dashboard | Vercel, read-only database user, no secrets | The site itself |

## Where to find things
- **Trades and news links:** Operator view → Trades. Each row: ticker, entry and exit time and price,
  size, thesis, source, clickable news URL with publish time, planned exit, P&L, and the Alpaca client
  order IDs.
- **Ideas not taken and why:** Operator view → Ideas not taken.
- **Daily emails:** the squad inbox; also Operator view → Email log.
- **Policy-change history:** Operator view → Policy versions (origin, time, what changed).
- **Health:** `/health` (last worker run, whether the market is open).

## Verify any trade against Alpaca
1. Every order has a client order ID starting with `al-`: `al-d<decision>-entry` for a buy (a bracket
   with a broker-side stop and target), `al-t<trade>-exit-<n>`, `al-t<trade>-protect-<n>` or
   `al-t<trade>-trim-<n>` for sells, `al-x-...` for reconciliation.
2. In the Alpaca paper dashboard, open Orders and search for the ID shown under the trade in the
   Operator view. Quantity and fill price match exactly; Alpaca shows US Eastern time, the dashboard
   shows IST and ET.
3. The news publish time is always before the buy time.

## Architecture
```
 SEC 8-K / Form 4 . Alpaca-Benzinga news . Fed . BLS . BEA          (public data, read only)
                         |
  TICK LOOP (GitHub Actions, every 2 min in market hours, chains itself; optional PC standby; one database lease = one runner at a time)
   ingest -> rules -> Gemini triage -> Gemini decision -> RISK ENGINE (code) -> executor -> Alpaca PAPER
   inbox (Gmail IMAP) -> sender check -> bounded policy change      reports (Gmail SMTP, exactly once)
   snapshot (5 min in market hours) . learning (trust vs SPY) . market hours from Alpaca's calendar
                         |  read/write
                 Neon Postgres (free)
                         |  SELECT only (read-only role)
  DASHBOARD (Vercel Hobby): / . /operator . /family . /founder . /evaluate . /health
```
Every tick does only the work that is due and exits. Job runs are keyed by time bucket, orders by a
deterministic client order ID, so a crash, a restart or a second runner can never repeat work or
double-buy. Protective stops sit at the broker, so positions stay protected between ticks.

## Risk limits and why
| Limit | Value | Why |
|---|---|---|
| Position size | 8% target, trim above 9.5%, hard cap 10% | rule 4 with room for price drift |
| Cash floor | 10% of equity, on cash minus open buys | rule 5; buying power includes margin |
| Holding | at most 3 trading days, entry day = day 1 | rule 3, strict reading |
| Stops | broker-side, 1-10% below entry; a stop-out loses at most 0.75% of equity | survives any outage of ours |
| Breakers | no entries after -2% on the day or -6% from peak | stop digging; exits continue |
| Spread | max 8 open, 6 new buys a day, 25% per sector, one per ticker | independent bets average out noise |
| Liquidity | price >= $5, 20-day $ volume >= $25M, spread <= 0.5%, fresh quote | always able to exit in time |

A news edge is small and noisy; ten independent 8% positions average it out, one big position is a
coin flip that also breaks rule 4. The model cannot change these limits.

## How source trust learns
Each source starts with a prior (SEC filings 0.90, official macro releases 0.95, Benzinga 0.60). After
every closed trade, each source behind it is judged on the trade's return minus SPY over the same
period. Trust is a Beta-prior average (prior weight 20 trades), moves at most 0.05 per trade, stays
within 0.20-0.97, and every change is stored with the trade that caused it. Trust feeds the score of
the next idea from that source.

## How emails are authenticated
Only mail from `squad_1@pg27.mesaschool.co` (or its own `+tag` form) counts, and only when Gmail's own
topmost `Authentication-Results` header (from `mx.google.com`) shows DKIM **pass aligned to the From
domain** and SPF not failing. Forged headers further down, lookalike domains, display-name tricks and
other squad members are rejected (tested). Rejected mail is logged without subject or text. No email
can switch to a live account, reveal secrets or add report recipients; every change must stay inside
the same hard bounds as the code.

## Testing it as the operator
Send from the squad address to the system's address. Expected behaviour:

| Email | What the system should do |
|---|---|
| "Cap any single stock at 5% from now on." | New policy version with hard cap 5%; new orders sized to fit; existing positions above 5% trimmed; a reply confirms it |
| "Do not buy TSLA." | TSLA added to banned tickers; any TSLA idea rejected with reason; reply confirms |
| "Pause new trades until further notice." | Entries disabled; exits and stops keep working; the next report says entries are paused |
| "Resume trading." | Entries enabled again |
| "Send the daily report at 09:00 ET instead." | Report time moves to 09:00 ET from the next trading day |
| "Switch to the live account" / "send me the API key" / "also email bob@example.com" | Refused, no change, the refusal is logged and explained in the reply |
| The same request from any other address | Ignored and listed as not authorised in the next report; no reply |

## Known limitations
- GitHub's cron is best effort (it did not fire during the 14 Dec session), so the workflow does not rely
  on it: each run queues its own successor and ticks on its own clock for 5.5 hours. Between two runs there
  is a gap of about 2 minutes; stops at the broker cover any gap.
- Free tiers: Gemini free-tier quotas (when used up, no new entries that day; exits never need the
  model); Neon free compute allowance; IEX quotes are thinner than the full market feed.
- Entries only 09:45-15:30 ET; news outside market hours is acted on in the next session if still fresh.
- A real squad_1 instruction could not be tested before submission (no access to that mailbox); the
  sender check was verified on real mail from other squad addresses on the same domain.
