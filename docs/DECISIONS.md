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
