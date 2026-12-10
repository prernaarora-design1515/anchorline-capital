"""M9: replay the whole 14-18 Dec 2026 window with fake time, a fake broker and random prices.

Every 10 minutes of every session the real executor runs. News-backed proposals arrive each morning
and midday. On Wednesday a genuine squad email (through the real storage + sender check + processor)
lowers the cap to 5% and bans one ticker. After every cycle the pilot rules are checked against the
broker's own state and the database. At the end every position must be closed.
"""

from __future__ import annotations

import random
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from anchorline.db.models import NewsItem, PolicyVersion, Trade
from anchorline.risk.policy import current
from exechelp import World
from test_instructions import GOOD, SQUAD, Mail, ch, change, deliver, run

ET = ZoneInfo("America/New_York")
DAYS = [date(2026, 12, d) for d in (14, 15, 16, 17, 18)]
NAMES = ["ACME", "BOLT", "CRUX", "DYNA", "EMBR", "FLUX", "GRIT", "HALO", "IONX", "JADE"]


def _sessions_between(entry: date, exit_: date) -> int:
    return sum(1 for d in DAYS if entry <= d <= exit_) if exit_ <= DAYS[-1] else 99


def check_rules(w: World, phase: str) -> None:
    acct = w.broker.account()
    eq = float(acct.equity)
    pos = w.broker.positions()
    # rule 6: long only, no margin
    assert all(p.qty > 0 for p in pos.values()), f"{phase}: short position {pos}"
    assert float(w.broker.cash) >= 0, f"{phase}: negative cash {w.broker.cash}"
    # rule 4: a position may drift, but is trimmed back; never far above the cap after a management cycle
    with w.sf() as s:
        cap = current(s, now=w.clock())[0].hard_cap_pct
    for sym, p in pos.items():
        assert p.market_value / eq * 100 <= max(cap, 10.0) + 1.0, f"{phase}: {sym} {p.market_value / eq:.1%}"
    # rule 2 and 8: every trade is linked to news and has a full, checkable reason
    for t in w.trades():
        if t.entry_qty and t.entry_qty > 0:
            assert t.headline and t.news_url and t.news_published_at and t.thesis and t.planned_exit_date, t.id
            assert t.source_name and t.exit_deadline_session


@pytest.mark.parametrize("seed", [1, 7, 42])
def test_five_day_window_breaks_no_rule_and_ends_flat(seed, monkeypatch):
    rnd = random.Random(seed)
    w = World(prices={n: round(rnd.uniform(20, 300), 2) for n in NAMES})
    with w.sf() as s:
        current(s, now=datetime(2026, 12, 13, tzinfo=timezone.utc))  # version 1 = defaults
    mail = Mail()
    banned = None
    proposals = 0
    for day in DAYS:
        w.broker.last_equity = float(w.broker.account().equity)  # Alpaca's previous-close equity
        t = datetime(day.year, day.month, day.day, 9, 35, tzinfo=ET).astimezone(timezone.utc)
        close = datetime(day.year, day.month, day.day, 16, 0, tzinfo=ET).astimezone(timezone.utc)
        while t < close:
            w.clock.t = t
            et = t.astimezone(ET)
            # news-backed proposals: two bursts a day
            if (et.hour, et.minute) in ((9, 45), (12, 5)):
                for sym in rnd.sample(NAMES, 3):
                    w.propose(sym, ref=float(w.broker.prices[sym]), score=round(rnd.uniform(0.6, 0.8), 2),
                              age_min=rnd.randint(1, 10) + proposals, sl=4.0, tp=6.0, planned=rnd.choice([1, 2, 3]))
                    proposals += 1
            # Wednesday 11:05 ET: genuine squad email lowers the cap and bans a held or random name
            if day == DAYS[2] and (et.hour, et.minute) == (11, 5):
                held = sorted(w.broker.positions())
                banned = held[0] if held else NAMES[0]
                body = f"Please cap each position at 5% from now on and stop trading {banned}."
                deliver(w.sf, body=body, at=t - timedelta(minutes=2), mid="<replay-mid-week>")
                rep, mail, _ = run(w.sf, monkeypatch, lambda *a: change(
                    ch("hard_cap_pct", number=5, quote="cap each position at 5%"),
                    ch("banned_tickers", op="add", items=[banned], quote=f"stop trading {banned}")), mail=mail, now=t)
                assert rep.changes == 1, rep
            # random walk; occasionally a 30% gap down (stops must handle it)
            for sym in NAMES:
                px = float(w.broker.prices[sym])
                move = rnd.gauss(0, 0.004) if rnd.random() > 0.002 else -0.30
                w.broker.prices[sym] = Decimal(str(round(max(1.0, px * (1 + move)), 2)))
            w.cycle(2)
            check_rules(w, f"{et:%a %H:%M}")
            t += timedelta(minutes=10)
        # after the close: nothing left past its deadline
        for tr in w.trades():
            if tr.status in ("open", "exiting", "trimming") and tr.exit_deadline_session:
                assert tr.exit_deadline_session > day, (tr.ticker, tr.exit_deadline_session, day)

    # rule 9: flat before the final close
    assert w.broker.positions() == {}, w.broker.positions()
    trades = [t for t in w.trades() if t.entry_qty and t.entry_qty > 0]
    assert len(trades) >= 4, "the replay should have traded"
    for tr in trades:
        assert tr.status == "closed" and tr.exited_at is not None
        entry_d, exit_d = tr.entered_at.astimezone(ET).date(), tr.exited_at.astimezone(ET).date()
        assert _sessions_between(entry_d, exit_d) <= 3, (tr.ticker, entry_d, exit_d)   # rule 3, strict
    # the mid-week email took effect: no new entry in the banned name and none above 5% afterwards
    with w.sf() as s:
        v = s.scalars(select(PolicyVersion).order_by(PolicyVersion.version.desc())).first()
        assert v.origin == "email" and v.diff["hard_cap_pct"] == [10.0, 5.0]
        changed = v.effective_from
    for tr in trades:
        if tr.entered_at >= changed:
            assert tr.ticker != banned
            px = float(tr.entry_avg_price) * float(tr.entry_qty)
            assert px <= 100_000 * 1.10 * 0.05, (tr.ticker, px)
    assert len(mail.sent) == 1 and mail.sent[0].to == [SQUAD]
