# M6: Email instructions during the pilot

## Flow
1. **Store** (`email/inbox.py`, every 5 min all day; 15 min overnight). Each message once, keyed on
   Message-ID. Only mail whose From is the squad address is stored in full; other mail is recorded as
   time + sender domain + "ignored" (the system address is a personal inbox).
2. **Authenticate before reading** (`inbox.sender_check`): exactly one From address, equal to
   `squad_1@pg27.mesaschool.co`; Gmail's own topmost `Authentication-Results` (mx.google.com) present;
   `dkim=pass` with the signing domain equal to the From domain; `spf` not `fail`. Display names,
   look-alike domains and other `@pg27` addresses fail. DMARC is recorded, not required (the domain
   publishes `p=none`, see ASSUMPTIONS #16). Nothing here was loosened.
3. **Split new text from quoted/forwarded text** (`instructions/quoting.py`): `>` lines, "On … wrote:",
   forwarded-message markers and Outlook header blocks start the quoted part. A forward with no marker
   is treated as entirely quoted. Only the new text (plus the subject, unless it is a forward) can
   carry an instruction.
4. **Interpret** (`instructions/interpret.py`):
   - fixed keyword rules (no model): pause / resume buying, sell a ticker, sell everything, and the
     never-allowed requests (live trading, revealing secrets, new recipients);
   - Gemini (role `decision`, free tier) proposes the rest as JSON limited to a fixed list of fields
     (`instructions/schema.py`). Fields that are not in the list (final day, stop-loss bounds, live
     mode, recipients) cannot be proposed at all.
5. **Apply deterministically** (`instructions/apply.py`):
   - each change counts only if its quoted evidence appears in the new text;
   - every value is validated by `risk.policy.Policy` (hard bounds = pilot rules: cap <= 10%, cash
     floor >= 10%, holding <= 3 days, etc.). Out-of-bounds values are refused, kept as they were, and
     explained in the reply;
   - lowering the cap also lowers the trim trigger and new-position size so they stay below it;
   - "sell everything" also pauses buying unless the same email says to keep buying (cautious reading);
   - a named future start time is honoured only for changes that make the pilot more cautious (applied
     at once); loosening changes with a future date are not applied, and the reply says so;
   - if the model misses a pause or sell that the keyword rules see, the cautious action is applied.
6. **Store and reply in one transaction** (`instructions/process.py`): claim the email (`processed_at`
   set only if empty), write the new `policy_versions` row (origin `email`, diff, email id), any
   `pilot_actions` (sell one / sell all), and the reply in `emails_out` (`reply:<email id>`). The reply
   goes only to the squad address, threaded with In-Reply-To, delivered exactly once by
   `email/outbox.py` (same Sent-folder check as the daily report).
7. **Enforce at once**:
   - risk engine: `ticker_not_banned`, `ticker_allowed`, `sector_not_banned`, `sector_allowed`,
     `source_not_banned` checks on every new order;
   - decision engine: banned sources' items are dropped, trust caps applied, restricted tickers skipped
     before any model call; standing instructions are passed to the decision model as owner guidance;
   - executor (`_policy_exit`): held positions in a banned ticker/sector, outside an allow-list, past a
     shortened holding period, or named in a sell order are sold at the next safe moment through the
     normal exit path, unless the email asked to keep them (`ban_exempt_tickers`). A tighter cap is
     enforced by the existing trim logic (trim trigger moves with the cap).
   - report time and optional report sections follow the policy.

## Never allowed, even from the squad
Live trading, revealing keys or secrets, adding recipients. These are refused by fixed rules and listed
in the reply under "Not done". Unauthorised mail is logged, never read for instructions, never answered,
and listed in the next daily report (EMAIL section).

## Model outage
Keyword actions (pause/resume/sell) still apply immediately. An email with nothing the keyword rules
understand waits up to 60 minutes for the model, then gets a reply asking to resend. Mail more than 48 h
old when first seen (after a long outage) is marked `stale` and not acted on.

## Ambiguity
When a request cannot be mapped with confidence, nothing is changed and the reply lists it under
"Not understood". When it can be read two ways, the more cautious reading is applied and stated.

## Known limits
- Mail between two accounts on the same Google Workspace domain may carry no `Authentication-Results`
  header. If genuine squad mail arrives that way, it is rejected (fails closed). This has to be checked
  with one real email from `squad_1@` before submission; see PROGRESS.md.
- `squad_1@` may be a Google Group that rewrites From; also only checkable with a real email.
