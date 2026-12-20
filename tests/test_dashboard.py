"""M8 dashboard: three audiences, read-only, no leaks, empty states, family maths, database down."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from anchorline.db.models import (Decision, EmailIn, EmailOut, Heartbeat, JobRun, LlmUsage, NewsItem, PolicyVersion,
                                  PortfolioSnapshot, Trade)
from anchorline.risk.policy import DEFAULT, as_params
from anchorline.web import app as webapp
from newshelp import make_db
from sighelp import seed_sources

NOW = datetime.now(timezone.utc).replace(microsecond=0)
PAGES = ["/", "/operator", "/family", "/founder", "/summary", "/karthik", "/anand", "/evaluate"]
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")


@pytest.fixture
def client(monkeypatch):
    def make(sf):
        monkeypatch.setattr(webapp, "get_session_factory", lambda: sf)
        monkeypatch.delenv("FAMILY_SHARE_DENOMINATOR", raising=False)
        return TestClient(webapp.app)
    return make


def populated():
    sf = make_db()
    with sf() as s:
        src = seed_sources(s)
        ni = NewsItem(source_id=src["sec_8k"].id, external_id="a1", url="https://www.sec.gov/Archives/x-index.htm",
                      headline="ACME 8-K: Item 2.02 results beat", event_type="earnings", published_at=NOW - timedelta(days=2),
                      fetched_at=NOW, scope="company", status="accepted", meta={})
        s.add(ni); s.flush()
        d = Decision(ticker="ACME", stage="decision", action="buy", status="approved", news_item_ids={"ids": [ni.id]},
                     mode="live", created_at=NOW - timedelta(days=2), score=Decimal("0.66"))
        skip = Decision(ticker="ZZZ", stage="risk", action="buy", status="rejected", news_item_ids={"ids": [ni.id]},
                        mode="live", created_at=NOW - timedelta(days=1), reason="risk: max_spread", score=Decimal("0.6"))
        s.add_all([d, skip]); s.flush()
        s.add(Trade(decision_id=d.id, ticker="ACME", status="closed", headline=ni.headline, source_name="SEC EDGAR 8-K",
                    news_url=ni.url, news_published_at=ni.published_at, thesis="Beat and raise; 1-3 day drift.",
                    planned_exit_date=NOW.date(), entered_at=NOW - timedelta(days=2), entry_qty=Decimal(80),
                    entry_avg_price=Decimal("100"), exited_at=NOW - timedelta(days=1), exit_qty=Decimal(80),
                    exit_avg_price=Decimal("103"), realized_pnl=Decimal("240"), return_pct=Decimal("0.03"),
                    exit_reason="take_profit", dry_run=False, created_at=NOW - timedelta(days=2), updated_at=NOW))
        s.add(Trade(decision_id=d.id, ticker="BETA", status="open", headline="BETA insider buy", source_name="SEC Form 4",
                    news_url="https://www.sec.gov/b", news_published_at=NOW - timedelta(hours=5), thesis="CEO bought $2M.",
                    planned_exit_date=NOW.date(), entered_at=NOW - timedelta(hours=4), entry_qty=Decimal(50),
                    current_qty=Decimal(50), entry_avg_price=Decimal("140"), dry_run=False,
                    created_at=NOW - timedelta(hours=4), updated_at=NOW))
        for i, (eq, spy) in enumerate([(100_000, 500), (100_100, 501), (100_300, 502), (101_000, 503)]):
            s.add(PortfolioSnapshot(taken_at=NOW - timedelta(days=3 - i), kind="intraday", equity=Decimal(eq),
                                    cash=Decimal("93000"), long_market_value=Decimal("7000"), spy_price=Decimal(spy),
                                    positions={"BETA": {"qty": "50", "mv": 7000.0}} if i == 3 else {}))
        s.add(PolicyVersion(version=1, origin="default", params=as_params(DEFAULT), effective_from=NOW - timedelta(days=5)))
        s.add(PolicyVersion(version=2, origin="email", params=as_params(DEFAULT), effective_from=NOW - timedelta(days=1),
                            diff={"hard_cap_pct": [10.0, 5.0]}, note="email 1: cap"))
        s.add(EmailIn(message_id="<a@x>", received_at=NOW, from_addr="squad_1@pg27.mesaschool.co", subject="Cap at 5%",
                      authenticated=True, classification="condition_change", outcome="done=1", processed_at=NOW))
        s.add(EmailIn(message_id="<b@x>", received_at=NOW, from_addr="*@gmail.com", authenticated=False,
                      classification="not_authorised", processed_at=NOW))
        s.add(EmailOut(dedup_key="reply:1", kind="reply", to_addrs={"to": ["squad_1@pg27.mesaschool.co"]},
                       subject="Re: Cap at 5%", body="b", status="sent", attempts=1, sent_at=NOW))
        s.add(Heartbeat(component="worker", last_beat_at=NOW, details={"phase": "session", "dry_run": False}))
        s.add(JobRun(job_name="ingest", run_key="k", started_at=NOW, status="ok"))
        s.add(LlmUsage(created_at=NOW, purpose="decision", model="gemini", input_tokens=1200, output_tokens=300,
                       cost_usd=Decimal("0.0021")))
        s.commit()
    return sf


@pytest.mark.parametrize("path", PAGES)
def test_every_page_opens_without_login_and_is_labelled(client, path):
    r = client(populated()).get(path)
    assert r.status_code == 200
    assert "Not investment advice" in r.text and "Account snapshot" in r.text and "IST" in r.text


@pytest.mark.parametrize("path", PAGES)
def test_empty_database_shows_sensible_empty_states(client, path):
    r = client(make_db()).get(path)
    assert r.status_code == 200
    assert "Traceback" not in r.text


@pytest.mark.parametrize("path", PAGES)
def test_no_email_addresses_keys_or_account_ids_are_exposed(client, path, monkeypatch):
    fake_key = "PK" + "SHOULDNOTAPPEAR123"  # split so the repo secret scan does not flag the test itself
    monkeypatch.setenv("ALPACA_API_KEY_ID", fake_key)
    r = client(populated()).get(path)
    assert not EMAIL_RE.search(r.text), EMAIL_RE.search(r.text)
    assert fake_key not in r.text and "PA3" not in r.text


def test_operator_view_has_trades_with_links_ideas_policy_email_health_and_cost(client):
    t = client(populated()).get("/operator").text
    assert 'href="https://www.sec.gov/Archives/x-index.htm"' in t and "Beat and raise" in t
    assert "+$240.00" in t and "take_profit" in t
    assert "ZZZ" in t and "max_spread" in t                      # idea not taken, with its reason
    assert "<svg" in t and 'class="spy"' in t                    # equity vs SPY
    assert "hard_cap_pct: 10.0" in t                             # policy change
    assert "squad (verified)" in t and "1 email(s) from outside senders were ignored" in t
    assert "1200 / 300" in t and "$0.00" in t                   # tokens and actual spend
    assert "SEC EDGAR 8-K" in t and "0.900" in t                 # source trust


def test_family_view_is_one_fourteenth_and_has_no_internal_costs(client):
    t = client(populated()).get("/family").text
    assert "1 of 14" in t and "$7,214.29" in t                   # 101,000 / 14
    assert "$7,142.86" in t                                      # starting 100,000 / 14
    assert "BETA" in t and "$500.00" in t                        # 7,000 / 14
    assert "token" not in t.lower() and "Gemini" not in t and "ZZZ" not in t


def test_family_share_is_configurable(client, monkeypatch):
    monkeypatch.setenv("DATABASE_URL_READONLY", "sqlite://")
    monkeypatch.setenv("FAMILY_SHARE_DENOMINATOR", "10")
    c = client(populated())
    monkeypatch.setenv("FAMILY_SHARE_DENOMINATOR", "10")
    t = c.get("/family").text
    assert "1 of 10" in t and "$10,100.00" in t


def test_summary_is_one_screen_with_health(client):
    t = client(populated()).get("/summary").text
    assert "$101,000.00" in t and "+1.00%" in t and "Healthy" in t and "Trades completed" in t
    assert "BETA" in t


def test_unhealthy_when_worker_heartbeat_is_old(client):
    sf = populated()
    with sf() as s:
        s.get(Heartbeat, "worker").last_beat_at = NOW - timedelta(hours=2)
        s.commit()
    assert "Worker offline" in client(sf).get("/summary").text


def test_staleness_alert_when_no_tick_for_15_minutes_during_market_hours(client):
    sf = populated()
    with sf() as s:
        hb = s.get(Heartbeat, "worker")
        hb.last_beat_at = NOW - timedelta(minutes=16)
        hb.details = {**(hb.details or {}), "sessions": [[(NOW - timedelta(hours=1)).isoformat(),
                                                          (NOW + timedelta(hours=5)).isoformat()]]}
        s.commit()
    t = client(sf).get("/summary").text
    assert "No worker tick for 16 min during US market hours" in t and "Worker offline" in t


def test_no_staleness_alert_outside_market_hours(client):
    sf = populated()
    with sf() as s:
        hb = s.get(Heartbeat, "worker")
        hb.last_beat_at = NOW - timedelta(minutes=40)
        hb.details = {**(hb.details or {}), "sessions": [[(NOW + timedelta(hours=3)).isoformat(),
                                                          (NOW + timedelta(hours=9)).isoformat()]]}
        s.commit()
    t = client(sf).get("/summary").text
    assert "during US market hours" not in t and "Healthy" in t


def test_database_down_gives_a_friendly_page_without_details(monkeypatch):
    def broken():
        raise RuntimeError("postgresql://ro:secretpw@host/db unreachable")

    monkeypatch.setattr(webapp, "get_session_factory", broken)
    r = TestClient(webapp.app).get("/operator")
    assert r.status_code == 503 and "secretpw" not in r.text and "cannot be reached" in r.text


def test_dashboard_is_read_only():
    routes = [r for r in webapp.app.routes if hasattr(r, "methods")]
    assert all(r.methods <= {"GET", "HEAD"} for r in routes)


def test_job_error_details_are_not_shown_publicly(client):
    sf = populated()
    with sf() as s:
        s.add(JobRun(job_name="report", run_key="r1", started_at=NOW, status="error",
                     error="SMTPRecipientsRefused: {'squad_1@pg27.mesaschool.co': (550, b'no')} via ep-secret-host.neon.tech"))
        s.commit()
    t = client(sf).get("/operator").text
    assert "SMTPRecipientsRefused" in t and "ep-secret-host" not in t and "squad_1@" not in t


def test_missing_database_setting_says_so_plainly(monkeypatch):
    monkeypatch.delenv("DATABASE_URL_READONLY", raising=False)
    monkeypatch.setattr(webapp, "get_session_factory", webapp._session_factory)
    r = TestClient(webapp.app).get("/")
    assert r.status_code == 503 and "not configured yet" in r.text


@pytest.mark.parametrize("path", PAGES)
def test_every_page_has_tour_theme_switch_and_submission_footer(client, path):
    t = client(populated()).get(path).text
    assert 'id="tour-btn"' in t and 'id="theme-btn"' in t and "data-tour=" in t
    assert "Assignment submission" in t and "Ready for assessment" in t and "14 to 18 December 2026" in t
    assert "Submitted for assessment" not in t
    assert "github.com/prernaarora-design1515/anchorline-capital" in t
    assert "<noscript" not in t  # content never depends on JavaScript: reveals are gated on html.js


def test_submitted_badge_only_after_the_owner_marks_it(client, monkeypatch):
    sf = populated()
    assert "Ready for assessment" in client(sf).get("/").text
    with sf() as s:
        s.add(Heartbeat(component="submission", last_beat_at=NOW, details={"submitted_on": "2026-12-15"}))
        s.commit()
    t = client(sf).get("/").text
    assert "Submitted for assessment" in t and "15 December 2026" in t and "Ready for assessment" not in t


def test_banner_shows_real_snapshot_time_and_last_tick(client):
    t = client(populated()).get("/summary").text
    assert "Account snapshot" in t and "Worker last ran" in t


def test_operator_shows_model_calls_today_and_quota_pause(client):
    from anchorline.db.models import LlmUsage

    sf = populated()
    with sf() as s:
        s.add(LlmUsage(created_at=NOW, purpose="triage", model="m1", ok=True))
        s.add(LlmUsage(created_at=NOW, purpose="decision", model="m2", ok=False, error="daily_quota: limit"))
        s.commit()
    t = client(sf).get("/operator").text
    assert "Model calls today" in t and "Free-tier limit reached today" in t and "exits and stops keep working" in t


def test_evaluate_page_has_live_checklist_and_how_to_verify(client):
    t = client(populated()).get("/evaluate").text
    assert "Requirements checklist" in t and "1 of 20" in t and "2 of 2 trades have a news link" in t
    assert "1 change(s) applied" in t and "al-d" in t and "Verify a trade against Alpaca" in t
    assert 'href="/evaluate"' in client(populated()).get("/").text  # linked from home


def test_operator_trade_shows_alpaca_client_order_id(client):
    t = client(populated()).get("/operator").text
    assert "-entry" in t and "al-d" in t


def test_summary_says_what_the_system_did_today(client):
    t = client(populated()).get("/summary").text
    assert "Today (" in t and "news item(s)" in t and "trade idea(s)" in t


def test_tabs_are_operator_family_founder_without_personal_names(client):
    t = client(populated()).get("/").text
    nav = t[t.index('<nav class="nav"'):t.index("</nav>")]
    for label, href in (("Operator", "/operator"), ("Family", "/family"), ("Founder", "/founder")):
        assert f'<a href="{href}">{label}</a>' in nav
    for page in PAGES:
        body = client(populated()).get(page).text
        assert "Karthik" not in body and "Anand" not in body


def test_founder_page_and_old_summary_address_show_the_same_view(client):
    sf = populated()
    a, b = client(sf).get("/founder"), client(sf).get("/summary")
    assert a.status_code == b.status_code == 200
    assert "The fund on one screen" in a.text and "The fund on one screen" in b.text


def test_ticker_shows_market_countdown_account_positions_and_news(client):
    from anchorline.web import data

    sf = populated()
    with sf() as s:
        hb = s.get(Heartbeat, "worker")
        if hb is None:
            hb = Heartbeat(component="worker", last_beat_at=NOW, details={})
            s.add(hb)
        opens = NOW + timedelta(hours=2)
        hb.details = {**(hb.details or {}), "sessions": [[o.isoformat(), (o + timedelta(hours=6, minutes=30)).isoformat()]
                                                    for o in (opens, opens + timedelta(days=1))]}
        s.commit()
        c = {"acct": data.account(s, 100_000.0), "n_done": 3}
        c["open"] = data.open_positions(s, c["acct"])
        items = data.ticker(s, c, now=NOW)
    keys = [x["k"] for x in items]
    assert keys[0] == "US market" and "Closed, opens" in items[0]["v"] and "(in 2h 00m)" in items[0]["v"]
    assert "Trades completed" in keys and any(x["v"] == "3 of 20" for x in items)
    assert "Next daily report" in keys
    assert any(k.startswith("News") and x.get("href", "").startswith("https://") for k, x in zip(keys, items))
    assert all(not EMAIL_RE.search(str(x["v"])) for x in items)
    page = client(sf).get("/").text
    assert 'class="ticker"' in page and "US market" in page


def test_home_hero_is_short_with_key_figures(client):
    t = client(populated()).get("/").text
    hero = t[t.index('<section class="hero">'):t.index("</section>")]
    lead = re.search(r'<p class="lead">(.*?)</p>', hero, re.S).group(1)
    assert len(lead.split()) <= 25
    for k in ("portfolio value", "return since start", "trades completed, target 20"):
        assert k in hero


def test_pages_are_fast_to_switch_cached_and_served_next_to_the_database(client):
    import json
    from pathlib import Path

    c = client(populated())
    r = c.get("/founder")
    assert "stale-while-revalidate=300" in r.headers["cache-control"] and "s-maxage=30" in r.headers["cache-control"]
    assert 'type="speculationrules"' in r.text and "prefetch" in r.text  # prerender/prefetch on hover
    assert c.get("/health").headers["cache-control"] == "no-store"  # health is always live
    cfg = json.loads((Path(__file__).parents[1] / "vercel.json").read_text(encoding="utf-8"))
    assert cfg["regions"] == ["sin1"]  # Neon is in ap-southeast-1 (Singapore); one region is allowed on Hobby
