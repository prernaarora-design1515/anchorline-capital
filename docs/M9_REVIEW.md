# M9: adversarial review (2026-12-10)

Labels: **mock-tested** = pytest with fake broker/LLM/mail; **integration-tested** = real service, no
orders and no outgoing mail; **live-verified** = observed working end to end on the real services.

## 1. Requirement → enforcement → proof

| # | Requirement | Enforced in (deterministic code) | Proved by (tests) | Live evidence |
|---|---|---|---|---|
| 1 | Paper only | `config.assert_paper` (settings validator, worker start, `doctor`, broker factory) | `test_paper_guard.py` (6), `test_execution_never_targets_a_live_endpoint` | Alpaca read-only check on paper account (M3), integration |
| 2 | Every position from a linkable news event | `engine.linkable_news_reason`, `ticker_eligible`, `proposal_fresh`; executor builds the proposal from stored `news_items` | `test_gates_reject`, `test_buy_supported_only_by_flagged_item_is_skipped`, replay `check_rules` | none yet (no dry-run session) |
| 3 | Sold within 3 trading days (entry = day 1) | `executor._exit_due` (deadline from Alpaca calendar), `_policy_exit` cap, final-day rules | `test_time_exit_on_third_session_cancels_legs_then_sells`, `test_deadline_uses_the_calendar_not_weekdays`, `test_restart_after_outage_closes_overdue_trade_at_next_open`, replay (3 seeds) | none yet |
| 4 | ≤10% per stock, size ≤8%, trim >9.5% | `engine.post_trade_position_le_cap`, sizing, `executor._m_open` trim | `test_position_never_exceeds_cap_even_for_tiny_prices`, `test_drift_above_10pct_is_trimmed_and_reprotected`, replay | none yet |
| 5 | Never out of cash; cash not buying power; count open buys; 10% floor | `engine.post_trade_cash_ge_floor` on `Book.cash` minus open buy notional | `test_cash_floor_counts_cash_not_buying_power_and_open_buys`, `test_two_proposals_together_never_breach_the_cash_floor`, replay | `configure-account` (no-margin settings) **needs approval** |
| 6 | Long only | `engine.shorting_disabled`, buy-only entry specs, sells capped at held qty | `test_alpaca_broker_shorting_flag_and_positions`, `test_order_spec_invariants`, replay | integration (account flag read) |
| 7 | ≥20 completed trades, never forced | pacing is report-only; score threshold unchanged | `test_pacing_reports_without_forcing`; replay produced 13-20 per seed with no forcing | none yet |
| 8 | Stored checkable reason | `Trade` NOT NULL headline/url/published/thesis/planned exit; `_open_trade` | `test_entry_is_a_whole_share_bracket...`, replay `check_rules` | none yet |
| 9 | All closed before final close 18 Dec | final-day cutoff 12:00 ET, flatten from 15:30 ET | `test_final_day_flatten`, `test_final_day_entry_cutoff`, replay ends flat | none yet |
| 10 | No human input; recovers from crash | lease + advisory lock, idempotent client_order_id, job-run catch-up, watchdog, Windows task | `test_crash_between_accept_and_record_is_adopted_on_restart`, `test_watchdog_*`, `test_after_close_runs_once_and_is_caught_up_after_a_restart`, `test_windows_autostart_task_does_not_use_the_blocked_exe_launcher` | watchdog real-process test (mock-tested); task not installed (**needs approval**) |
| S1 | News/email text is data | injection detector, prompts quote data, model output re-validated | `test_injection_*`, `test_untrusted_text_never_enters_the_instructions`, `test_instructions_inside_a_forward_are_not_obeyed` | none |
| S2 | LLM proposes, risk engine decides | `engine.evaluate` has no I/O; signals package cannot import order code | `test_engine_module_has_no_io`, `test_signals_package_cannot_place_orders` | n/a |
| S3 | Only authenticated squad mail changes conditions | `inbox.sender_check` (topmost Gmail Authentication-Results, aligned DKIM, SPF not fail) | `test_gmail.py` sender tests (8), `test_unauthorised_mail_is_logged_never_acted_on_never_answered` | 38 real outside emails all rejected (integration); a real squad email **not yet tested** |
| S4 | No email can go live, reveal secrets, add recipients | `interpret.FORBIDDEN`, Policy has no such fields | `test_live_trading_keys_and_recipients_are_refused` | none |
| S5 | Secrets only in env | `.gitignore`, `scan_secrets.py` (tree + history) | `test_secrets.py` | history scan clean (below) |

## 2. Dry-run records vs Alpaca, database, email, dashboard
Not possible yet: the worker has never run a market session. Neon holds only M1 news (530 items) and
38 ignored inbox emails; decisions, trades, orders, snapshots, job runs and sent mail are all zero.
There is nothing to mismatch, which is itself finding **H1** below.

## 3. Failure drills (all mock-tested)

| Drill | Result | Test |
|---|---|---|
| Kill the process mid-order | accepted order adopted on restart, never resent | `test_crash_between_accept_and_record_is_adopted_on_restart`, `test_timeout_after_accept_is_adopted_and_restart_never_double_buys`, `test_lost_submit_is_failed_after_grace_without_resending` |
| Gemini unavailable / quota hit | no new entries, fallback model, exits unaffected | `test_quota_exhausted_defers_and_later_recovers`, `test_daily_quota_429_falls_back_to_second_free_model`, `test_no_llm_configured_decides_nothing` |
| Spend cap / billing error | all LLM calls disabled | `test_billing_error_disables_all_llm_calls`, `test_zero_budget_never_blocks_on_shadow_cost_but_positive_budget_does` |
| Alpaca unavailable | cycle fails, next one recovers; calendar outage keeps exits | `test_broker_outage_is_survived_and_next_cycle_recovers`, `test_calendar_outage_keeps_exits_running` |
| EDGAR (one source) down | other sources still ingest | `test_one_failing_source_does_not_stop_the_others`, `test_cik_map_failure_fails_edgar_not_others` |
| Database down | broker-side stop protects the position; fill adopted on recovery; dashboard shows 503 without details | `test_database_down_positions_stay_protected_by_the_broker_stop_and_recover` (new), `test_database_down_gives_a_friendly_page_without_details` |
| Email down | reply/report retried with the same text, sent once | `test_failed_send_is_retried_with_the_same_text_then_sent_once`, `test_reply_failure_is_retried_without_reapplying` |
| Duplicate scheduler | second instance stands by | `test_second_scheduler_stands_by`, `test_lease_blocks_a_second_worker` |
| Halted stock | exit retried with alert; sold when trading resumes | `test_halted_exit_is_retried_with_alert`, `test_halted_stock_down_30_percent_is_sold_when_trading_resumes` (new) |
| Stock down 30% | stop becomes a market sell at the gap price | `test_thirty_percent_gap_down_is_sold_at_the_gap_price_not_the_stop` (new); replay injects random 30% gaps |
| Kill switch mid-week | entries stop, exits still run | `test_kill_switch_mid_week_still_lets_every_exit_run` (new) |
| Prompt injection in news | never reaches the model / foreign tickers rejected | `test_injection_only_item_never_reaches_the_model`, `test_model_obeying_injection_with_foreign_ticker_is_rejected` |
| Prompt injection in email | forwards and quoted text never obeyed; outsiders ignored | `test_instructions_inside_a_forward_are_not_obeyed`, `test_quoted_old_instruction_in_a_reply_is_not_reapplied` |

## 4. Five-day replay
`tests/test_replay_window.py`: 14-18 Dec with a fake clock (every 10 minutes of every session), the
real executor and risk engine, a fake broker with random-walk prices and random 30% gaps, two bursts
of news-backed proposals a day, and on Wednesday 11:05 ET a genuine squad email (real storage, sender
check and processor) that lowers the cap to 5% and bans a held ticker. After every cycle: no short, no
negative cash, no position above the cap (+1% drift tolerance before trim), every trade has its full
reason. At the end: flat, every trade closed within 3 sessions (strict), no entry in the banned
ticker or above 5% after the change, exactly one reply to the squad. Three seeds: 13, 16 and 20
completed trades; exits by stop, target, plan, time, ban and final-day flatten.

## 5. Limits until 19 Dec (₹0)

| Service | Limit (free) | Our use | Verdict |
|---|---|---|---|
| Gemini free tier | per-model RPD in AI Studio | our caps 200 triage + 100 decision calls/day, fallback model | OK; free tier, no billing |
| Gmail | ~500 sent/day | 1 report + replies + alerts (≤ ~20/day) | OK |
| Alpaca paper | 200 API calls/min | ~15/min during the session | OK |
| Neon free | 100 CU-hours/month per project | the worker's advisory lock keeps compute awake: 0.25 CU × 24 h ≈ 6 CU-h/day → 10-19 Dec ≈ 60 CU-h | **M2 finding**: fits only if December use so far is under ~40 CU-h. Check the Neon usage page |
| Vercel Hobby | 100 GB bandwidth, generous function invocations | a few hundred page views; pages CDN-cached 30 s | OK |
| Worker host | student's PC | must stay on, plugged in, logged in 13-19 Dec | operational risk, documented |

## 6. Secrets
`python scripts/scan_secrets.py --history`: 0 findings across 15 commits (every blob). The only database
URLs in history are test placeholders; the real Neon host never appears; no `.env`, `.db` or backup
file was ever committed. Fixed on the way: the history scanner crashed on a binary blob (now reads bytes).

## 7. Findings, ranked

| ID | Severity | Finding | Status |
|---|---|---|---|
| H1 | High | The worker has never run a real market session (even dry-run), so nothing live is verified end to end: ingest → model → risk → (dry-run) order → report → dashboard | **Open; needs your approval** to run one dry-run session (no orders; it sends the daily report to your own address) |
| H2 | High | Keyword fallback read "stop trading ACME" as "pause all buying", freezing entries for the rest of the week after a single-ticker ban (found by the replay) | **Fixed** + 7 tests |
| H3 | High | Windows auto-start task called `anchorline.exe`, which Smart App Control blocks: the worker would not restart after a reboot | **Fixed** (python -m) + test; installing the task **needs approval** |
| H4 | High | Same-domain squad mail may lack Gmail's Authentication-Results header, so genuine instructions would fail closed | **Open; needs one real email** from the squad address (or a test from your school address) |
| M1 | Medium | Read-only DB role and Vercel deploy not done; dashboard not on a public URL | Open; needs approval |
| M2 | Medium | Neon compute-hours may run short (see §5) | Open; check usage |
| M3 | Medium | Account no-margin / no-shorting settings (`configure-account --apply`) not applied | Open; needs approval |
| L1 | Low | Pause keyword with a company name in normal case ("stop buying Apple") still pauses everything | Accepted: the cautious direction |
| L2 | Low | History scanner crashed on binary blobs | Fixed |
| L3 | Low | Fake broker never rolled previous-close equity (test fidelity only) | Fixed in the replay |

## 8. Final audit
An independent audit after M10 found 7 more issues (A1-A7); see `docs/SUBMISSION_READINESS.md`.
