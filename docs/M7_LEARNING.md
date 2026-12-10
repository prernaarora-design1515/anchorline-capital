# M7: Learning which sources to trust

**Method (`learning/trust.py`, `beta-prior-v1`)**

    trust = (prior x 20 + sum(weight x outcome)) / (20 + sum(weight)),   clamped to [0.20, 0.97]

- **prior**: the source's starting trust (`sources.trust_prior`: SEC 0.90, Fed/BLS/BEA 0.95,
  Benzinga 0.60). It counts as 20 imaginary trades, so a few results cannot swing it.
- **outcome**: judged on the trade's return minus SPY's return over the same holding period, so a
  market-wide move is neither credited to nor blamed on the source:
  - 1 if the excess is above +0.25%;
  - 0 if it is below -0.25%;
  - 0.5 in between.

  If SPY data is unavailable, the raw return is used and the stored note says so.
- **weight**: when k sources supported a trade, each gets 1/k of the credit.
- **one update moves trust by at most 0.05.**

**When it runs:** after each market close (in the scheduler's `after_close` job), learning from every
closed real trade not yet learned from. It also runs from `anchorline trust-history --learn`.

**Exactly once:** the unique key `(source, trade)` means each trade is learned from once.

**Traceable:** every `trust_updates` row stores trust before and after, the trade, its return, SPY's
return, the excess, the outcome, the weight, the event type and a plain-language note.

**Why it matters:** the decision score multiplies by `0.5 + 0.5 x trust`, plus a weak-source penalty
below 0.7. A source that keeps leading to losses therefore lowers the score of trades it supports.
In the tests, 12 losses push SEC 8-K trust below 0.7, and a trade that passed the 0.55 threshold
before no longer passes.

**Outcomes by event type** (earnings, insider purchase, …) are recorded and shown in the daily report
and the dashboard. They are never used to tune risk limits automatically.

**The squad's own controls:** the squad can also cap a source's trust or ban a source by email (M6).
Those caps are applied on top of the learned value.
