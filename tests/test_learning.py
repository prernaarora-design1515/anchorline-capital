"""M7: source trust learns from closed trades, judged against SPY; traceable, bounded, and it changes
which trades pass the decision threshold."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select

from anchorline.db.models import Decision, NewsItem, Source, Trade, TrustUpdate
from anchorline.learning.trust import (CEILING, FLOOR, MAX_STEP, N0, outcome_of, outcomes_by_event, trust_from,
                                       trust_history, update_trust)
from anchorline.signals import score as scoring
from newshelp import make_db
from sighelp import seed_sources

NOW = datetime(2026, 12, 16, 22, 0, tzinfo=timezone.utc)


class W:
    def __init__(self):
        self.sf = make_db()
        with self.sf() as s:
            self.src = {k: v.id for k, v in seed_sources(s).items()}
            s.commit()
        self.n = 0

    def trade(self, ret: float, *, sources=("alpaca_benzinga",), event="earnings", dry=False, status="closed") -> int:
        self.n += 1
        with self.sf() as s:
            ids = []
            for k in sources:
                ni = NewsItem(source_id=self.src[k], external_id=f"e{self.n}{k}", url=f"https://x.test/{self.n}{k}",
                              headline="h", event_type=event, published_at=NOW - timedelta(days=2), fetched_at=NOW,
                              scope="company", status="accepted", meta={})
                s.add(ni); s.flush(); ids.append(ni.id)
            d = Decision(ticker="ACME", stage="decision", action="buy", status="approved", news_item_ids={"ids": ids}, mode="live",
                         created_at=NOW - timedelta(days=2))
            s.add(d); s.flush()
            t = Trade(decision_id=d.id, ticker="ACME", status=status, headline="h", source_name="s", news_url="u",
                      news_published_at=NOW - timedelta(days=2), thesis="t", planned_exit_date=NOW.date(),
                      dry_run=dry, entered_at=NOW - timedelta(days=1, hours=5), exited_at=NOW - timedelta(hours=self.n),
                      return_pct=Decimal(str(ret)), created_at=NOW - timedelta(days=2), updated_at=NOW)
            s.add(t); s.commit()
            return t.id

    def trust(self, key) -> float:
        with self.sf() as s:
            return float(s.scalar(select(Source.trust_score).where(Source.key == key)))


def test_formula_shrinks_hard_and_is_bounded():
    assert trust_from(0.6, []) == 0.6
    assert abs(trust_from(0.6, [(1, 0.0)]) - 0.6 * N0 / (N0 + 1)) < 1e-12  # one loss moves it a little
    assert trust_from(0.6, [(1, 0.0)] * 500) == FLOOR and trust_from(0.6, [(1, 1.0)] * 500) == CEILING
    assert (outcome_of(0.01), outcome_of(-0.01), outcome_of(0.001)) == (1.0, 0.0, 0.5)


def test_judged_against_spy_not_raw_return():
    w = W()
    w.trade(0.02)  # +2%, but SPY +3% over the same period: the source led us to underperform
    update_trust(w.sf, spy_return=lambda a, b: 0.03, now=NOW)
    assert w.trust("alpaca_benzinga") < 0.6
    with w.sf() as s:
        u = s.scalars(select(TrustUpdate)).one()
        assert float(u.excess_return) == -0.01 and float(u.outcome) == 0.0 and "SPY +3.00%" in u.note
        assert float(s.scalars(select(Trade)).one().spy_return_pct) == 0.03


def test_market_wide_drop_is_not_blamed_on_the_source():
    w = W()
    w.trade(-0.03)  # stock -3% while SPY -4%: actually outperformed
    update_trust(w.sf, spy_return=lambda a, b: -0.04, now=NOW)
    assert w.trust("alpaca_benzinga") > 0.6


def test_repeated_losses_lower_weight_and_block_a_trade_that_passed_before():
    w = W()
    kw = dict(conviction=0.62, distinct_sources=1, excess_move=0.0, priced_in="no", age_hours=0.5,
              has_conflict=False, action="buy")
    before = scoring.compute(cited_trusts=[w.trust("sec_8k")], **kw)
    assert before.passes
    for _ in range(12):
        w.trade(-0.02, sources=("sec_8k",))
    rep = update_trust(w.sf, spy_return=lambda a, b: 0.0, now=NOW)
    assert rep.trades == 12 and rep.updates == 12
    after = scoring.compute(cited_trusts=[w.trust("sec_8k")], **kw)
    assert w.trust("sec_8k") < 0.7 and not after.passes
    with w.sf() as s:  # every step traced to the trade that caused it, each step small
        hist = trust_history(s, "sec_8k")
    assert len(hist) == 12 and all(h["after"] < h["before"] and h["before"] - h["after"] <= MAX_STEP + 1e-9 for h in hist)
    assert all(hist[i]["after"] == hist[i + 1]["before"] for i in range(11))


def test_each_trade_learned_once_and_dry_runs_and_open_trades_ignored():
    w = W()
    w.trade(0.03)
    w.trade(0.05, dry=True)
    w.trade(0.05, status="open")
    r1 = update_trust(w.sf, spy_return=None, now=NOW)
    r2 = update_trust(w.sf, spy_return=None, now=NOW)
    assert (r1.trades, r2.trades) == (1, 0)
    with w.sf() as s:
        u = s.scalars(select(TrustUpdate)).one()
        assert "SPY unavailable" in u.note


def test_credit_is_split_between_sources_and_spy_failure_falls_back():
    w = W()
    w.trade(-0.05, sources=("sec_8k", "alpaca_benzinga"))

    def boom(a, b):
        raise TimeoutError("data down")

    update_trust(w.sf, spy_return=boom, now=NOW)
    with w.sf() as s:
        ups = s.scalars(select(TrustUpdate)).all()
    assert len(ups) == 2 and all(float(u.weight) == 0.5 for u in ups)
    assert w.trust("sec_8k") < 0.9 and w.trust("alpaca_benzinga") < 0.6


def test_outcomes_by_event_type_are_reported():
    w = W()
    w.trade(0.03, event="earnings")
    w.trade(-0.03, event="earnings")
    w.trade(0.04, event="insider_purchase", sources=("sec_form4",))
    update_trust(w.sf, spy_return=lambda a, b: 0.0, now=NOW)
    with w.sf() as s:
        g = {x["event_type"]: x for x in outcomes_by_event(s)}
    assert g["earnings"]["trades"] == 2 and g["earnings"]["right"] == 1 and g["earnings"]["wrong"] == 1
    assert g["insider_purchase"]["avg_return"] == 0.04
