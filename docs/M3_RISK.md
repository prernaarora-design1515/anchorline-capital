# M3: risk engine and execution

Code: `src/anchorline/risk/` (policy, engine, sectors) and `src/anchorline/execution/` (broker interface,
Alpaca paper adapter, fake broker, executor). The risk engine is pure Python: no LLM, no network, no
database. The LLM only proposes (M2); this engine approves, resizes or rejects every buy.

## Limits and why (defaults; stored in `policy_versions`, changeable by authenticated email in M6)

Every limit has a hard bound in code (`risk/policy.py`). A change that breaks a bound is refused, so no
email can loosen a pilot rule.

| Limit | Default | Hard bound | Why |
|---|---|---|---|
| Target size of a new position | 8% of equity | ≤ 8% | Rule 4. |
| Hard cap per stock | 10% | ≤ 10% | Rule 4; re-checked on the final order numbers. |
| Trim trigger | 9.5% | ≤ 9.5% | Rule 4: if a holding drifts above 9.5% it is sold back toward 8%. |
| Cash floor | 10% of equity, measured on **cash** minus open buy orders | ≥ 10% | Rule 5. Buying power (margin) is never used. |
| Holding limit | 3 sessions, entry day = day 1 | ≤ 3 | Rule 3, strict reading; sessions come from Alpaca's calendar. |
| Max open positions | 8 | ≤ 11 | 8 × 8% = 64% invested at most; 11 × 8% = 88% would still keep the 10% floor. |
| Max new buys per day | 6 | ≤ 12 | 20+ completed trades over 5 days needs about 4/day; 6 leaves room without churning. |
| Max per sector | 25% | ≤ 40% | About 3 full positions; one sector shock cannot cost more than about a quarter of the book. Sector = SIC division from SEC EDGAR; unknown sectors share one bucket. |
| Risk per trade | 0.75% of equity at the stop | ≤ 1.5% | With a 4% stop this allows 18.75%, so 8% binds; with a 10% stop it cuts the size to 7.5%. Wide stops get smaller positions. |
| Min price / liquidity | $5; 20-day ADV ≥ $25M | ≥ $1 / ≥ $1M | An $8k order is ≤ 0.03% of a day's volume, so the 3-day exit is always possible. |
| Max spread | 50 bps | ≤ 100 bps | Wide spreads cost more than a typical news edge. |
| Quote age | 60 s | ≤ 300 s | Stale data never opens a position. |
| Chase limit | ask ≤ decision reference + 1.5% | ≤ 5% | If the stock ran away after the decision, the edge is gone. |
| Proposal age | 30 min | ≤ 240 min | A proposal stuck behind a closed window is dropped, not traded late. |
| Daily loss breaker | −2% vs previous close equity | ≤ 5% | Stops new entries for the day; exits continue. |
| Drawdown breaker | −6% from peak equity | ≤ 15% | Stops new entries; protects the $100k from a losing streak. |
| Final day (18 Dec) | no entries after 12:00 ET; flatten from 15:30 ET | flatten before 15:50 | Rule 9 (Q1 default). |
| Unexplained position | alert + close | policy flag | Rules 2/3 (Q2 default). |
| Kill switch / dry run | env `KILL_SWITCH`, `DRY_RUN` (default true) | — | Kill switch blocks entries only; exits always run. Dry run records but sends nothing. |

## Orders

- **Entry:** one bracket order, whole shares, marketable limit (ask + 20 bps, rounded up to the cent),
  `time_in_force=gtc`, `extended_hours=false`. The take-profit and stop-loss legs live **at Alpaca**, so
  the stop survives a worker outage. Alpaca docs (2026-12-09): brackets allow only `day` or `gtc` and
  no extended hours; prices take 2 decimals at ≥ $1 and 4 below; cancelling one leg cancels the group.
- **Unfilled entry:** cancelled after 5 minutes. **Partial fill:** cancel the rest. The legs never
  activated, so the filled shares get a separate OCO (stop + target) sell.
- **Exit (time, final day):** cancel the protective legs, wait until the broker confirms, then send a
  market sell (`day`). Shares are held by open sell orders until the cancel settles, so selling first
  would be rejected. An exit still unfilled after 3 minutes (halt) is cancelled, re-sent and alerted.
- **Trim:** cancel protection, sell down to 8%, re-place an OCO for the remaining shares.
- **Idempotency:** deterministic ids (`al-d<decision>-entry`, `al-t<trade>-protect|exit|trim-<n>`). The
  order row is committed before the broker call. A timeout is resolved by looking the id up, never by
  resending; a duplicate id is adopted. A lost submit is marked failed after 90 s and never re-sent.
- **Reconcile every cycle:** the broker is the truth. A position without an active trade raises a
  critical alert and (by default) is closed. A trade the broker no longer holds is closed from the fill
  that sold it.
- **Lease:** a database lock with expiry. A second worker cannot trade at the same time.

## Not verified live yet (needs Alpaca paper keys)

- OCO order shape for protecting a partial fill (`order_class=oco`, limit + stop): mapped per docs and
  tested against the fake; confirm on the first live partial fill.
- The error text Alpaca returns for a duplicate `client_order_id` (the docs don't state it). The code
  also falls back to a lookup by id.
- `configure-account --apply` (sets `no_shorting=true`, `max_margin_multiplier=1`) is written but **not
  run**: it changes account settings and needs your go-ahead.
- PROMPTS.md asks for one small order in the development account, during market hours, closed
  afterwards. That is waiting on keys and on your approval.
