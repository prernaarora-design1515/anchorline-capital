"""M10 release helpers: reset keeps priors and news, refuses at the wrong time; release checks; phases."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from anchorline.db import models as m
from anchorline.execution.fake import weekday_sessions
from anchorline.ops.release import ResetRefused, release_checks, reset_test_data, upcoming_phases
from anchorline.risk.policy import current
from exechelp import World
from test_execution import open_acme

BEFORE = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)


def dirty_world():
    w = World()
    open_acme(w)
    with w.sf() as s:
        src = s.scalars(select(m.Source)).first()
        src.trust_score = Decimal("0.55")
        s.add(m.Heartbeat(component="worker", last_beat_at=BEFORE - timedelta(hours=2), details={}))
        s.add(m.EmailIn(message_id="<keep@x>", from_addr="*@gmail.com", authenticated=False))
        current(s, now=BEFORE)
        s.commit()
    return w


def n(sf, t):
    with sf() as s:
        return s.scalar(select(func.count()).select_from(t))


def test_plan_changes_nothing():
    w = dirty_world()
    out = reset_test_data(w.sf, apply=False, now=BEFORE)
    assert out["would_delete"]["trades"] == 1 and not out["applied"] and n(w.sf, m.Trade) == 1


def test_reset_deletes_test_records_keeps_news_priors_and_inbound_log():
    w = dirty_world()
    news, mails = n(w.sf, m.NewsItem), n(w.sf, m.EmailIn)
    out = reset_test_data(w.sf, apply=True, now=BEFORE)
    assert out["applied"]
    for t in (m.Trade, m.Order, m.Decision, m.JobRun, m.Heartbeat, m.PortfolioSnapshot):
        assert n(w.sf, t) == 0, t
    assert n(w.sf, m.NewsItem) == news and n(w.sf, m.EmailIn) == mails
    with w.sf() as s:
        assert all(x.trust_score == x.trust_prior for x in s.scalars(select(m.Source)))
        assert [v.version for v in s.scalars(select(m.PolicyVersion))] == [1]


def test_reset_refused_on_or_after_the_first_trading_day():
    w = dirty_world()
    with pytest.raises(ResetRefused, match="first trading day"):
        reset_test_data(w.sf, apply=True, now=datetime(2026, 12, 14, 14, 0, tzinfo=timezone.utc))
    assert n(w.sf, m.Trade) == 1


def test_reset_refused_while_the_worker_is_running():
    w = dirty_world()
    with w.sf() as s:
        s.get(m.Heartbeat, "worker").last_beat_at = BEFORE - timedelta(minutes=1)
        s.commit()
    with pytest.raises(ResetRefused, match="worker is running"):
        reset_test_data(w.sf, apply=True, now=BEFORE)


def settings(**kw):
    base = dict(alpaca_base_url="https://paper-api.alpaca.markets", trading_start_date=date(2026, 12, 14),
                dry_run=False, kill_switch=False, report_recipients=["squad_1@pg27.mesaschool.co"],
                mail_address="system@example.test", environment="production")
    base.update(kw)
    return SimpleNamespace(**base)


def test_release_checks_pass_for_a_clean_grading_setup():
    cs = release_checks(settings(), today=date(2026, 12, 13), acct={"equity": 100000.0, "cash": 100000.0},
                        positions=0, open_orders=0, shorting_enabled=False)
    assert all(c.ok for c in cs), [c for c in cs if not c.ok]


@pytest.mark.parametrize("flag", [True, None])
def test_release_check_fails_if_shorting_is_still_enabled_or_unknown(flag):
    cs = release_checks(settings(), today=date(2026, 12, 13), acct={"equity": 100000.0, "cash": 100000.0},
                        positions=0, open_orders=0, shorting_enabled=flag)
    assert [c.name for c in cs if not c.ok] == ["shorting disabled on the account"]


@pytest.mark.parametrize("kw,failing", [
    ({"dry_run": True}, "dry run off for the window"),
    ({"report_recipients": ["someone@example.test"]}, "report goes to the squad"),
    ({"report_recipients": ["squad_1@pg27.mesaschool.co", "x@example.test"]}, "report goes to the squad"),
    ({"kill_switch": True}, "kill switch off"),
    ({"environment": "development"}, "environment is production"),
])
def test_release_checks_catch_wrong_settings(kw, failing):
    cs = release_checks(settings(**kw), today=date(2026, 12, 13))
    assert [c.name for c in cs if not c.ok] == [failing]


def test_release_checks_catch_a_used_account():
    cs = release_checks(settings(), today=date(2026, 12, 13), acct={"equity": 99000.0, "cash": 90000.0},
                        positions=2, open_orders=1)
    assert {c.name for c in cs if not c.ok} == {"account equity $100,000", "account cash $100,000",
                                               "zero positions", "zero open orders",
                                               "shorting disabled on the account"}


def test_upcoming_phases_follow_the_calendar_in_order():
    cal = weekday_sessions(date(2026, 12, 11), date(2026, 12, 18))
    ph = upcoming_phases(cal, datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc))  # Saturday
    assert ph[0][0] == "premarket" and ph[0][1].date() == date(2026, 12, 14)
    assert [p for p, _ in ph[:6]] == ["premarket", "opening_wait", "session", "closing", "after_close", "overnight"]
    assert ph[1][1] == datetime(2026, 12, 14, 14, 30, tzinfo=timezone.utc)  # 09:30 ET = 20:00 IST


def test_squad_plus_the_systems_own_mailbox_is_allowed_but_nobody_else():
    ok = release_checks(settings(report_recipients=["squad_1@pg27.mesaschool.co", "system@example.test"]),
                        today=date(2026, 12, 13), acct={"equity": 100000.0, "cash": 100000.0},
                        positions=0, open_orders=0, shorting_enabled=False)
    assert all(c.ok for c in ok), [c for c in ok if not c.ok]
    bad = release_checks(settings(report_recipients=["system@example.test"]), today=date(2026, 12, 13),
                         acct={"equity": 100000.0, "cash": 100000.0}, positions=0, open_orders=0,
                         shorting_enabled=False)
    assert not next(c for c in bad if c.name == "report goes to the squad").ok
