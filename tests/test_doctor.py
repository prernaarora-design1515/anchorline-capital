"""doctor checks every connection with fakes, and never places an order."""

from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from anchorline.db.models import Base
from anchorline.doctor import Deps, format_results, run_doctor

ORDER_METHODS = (
    "submit_order",
    "replace_order_by_id",
    "cancel_order_by_id",
    "cancel_orders",
    "close_position",
    "close_all_positions",
    "exercise_options_position",
)


class FakeTradingClient:
    def __init__(self):
        self.order_calls: list[str] = []

    def __getattr__(self, name):
        if name in ORDER_METHODS:
            def _forbidden(*a, **k):
                self.order_calls.append(name)
                raise AssertionError(f"doctor called {name}")
            return _forbidden
        raise AttributeError(name)

    def get_account(self):
        return SimpleNamespace(status="ACTIVE", equity="100000", cash="100000", trading_blocked=False, account_blocked=False)

    def get_account_configurations(self):
        return SimpleNamespace(no_shorting=True, max_margin_multiplier="1")

    def get_clock(self):
        return SimpleNamespace(is_open=False, next_open=datetime(2026, 12, 10, 14, 30, tzinfo=timezone.utc))

    def get_calendar(self, req):
        return [SimpleNamespace(date=date(2026, 12, 10))] * 7


class FakeNewsClient:
    def get_news(self, req):
        return SimpleNamespace(data={"news": [SimpleNamespace(headline="Acme beats estimates", url="https://example.test/a")]})


class FakeModels:
    def get(self, *, model):
        return SimpleNamespace(name=f"models/{model}")


def _engine(migrated=True):
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    if migrated:
        Base.metadata.create_all(eng)
        with eng.begin() as c:
            c.exec_driver_sql("CREATE TABLE alembic_version (version_num VARCHAR(32))")
            c.exec_driver_sql("INSERT INTO alembic_version VALUES ('0001')")
    return eng


def _deps(trading, **over):
    sent = {}

    def send_mail(settings, to, subject, body, idempotency_key=None):
        sent["subject"] = subject
        sent["to"] = to
        return "re_123"

    def find_mail(settings, token):
        if token != sent.get("subject"):
            return None
        return {"id": "in_1", "authentication": {"spf": "pass", "dkim": "pass", "dmarc": "gray"}}

    base = dict(
        trading_client=lambda s: trading,
        news_client=lambda s: FakeNewsClient(),
        gemini_client=lambda s: SimpleNamespace(models=FakeModels()),
        http_get=lambda url, headers, timeout: SimpleNamespace(status_code=200, text="<feed><entry></entry><entry></entry></feed>"),
        engine=lambda url: _engine(),
        send_mail=send_mail,
        find_mail=find_mail,
    )
    base.update(over)
    return Deps(**base), sent


def test_all_checks_pass_with_fakes_and_no_orders(settings):
    trading = FakeTradingClient()
    deps, sent = _deps(trading)
    results = run_doctor(settings, deps)
    assert all(r.ok for r in results), format_results(results)
    names = [r.name for r in results]
    assert names == [
        "paper_guard", "alpaca_account", "alpaca_clock_calendar", "alpaca_news",
        "sec_edgar", "gemini", "database", "email_send", "email_read",
    ]
    assert trading.order_calls == []
    assert sent["to"] == [settings.mail_address]  # probe goes only to the system mailbox
    assert "Orders placed: 0" in format_results(results)


def test_broker_reader_has_no_order_methods():
    from anchorline.broker.alpaca import BrokerReader

    assert not [m for m in dir(BrokerReader) if any(w in m for w in ("order", "submit", "close", "cancel", "replace"))]


def test_doctor_source_never_mentions_order_methods():
    import inspect

    import anchorline.doctor as d

    src = inspect.getsource(d)
    for m in ORDER_METHODS:
        assert m not in src


def test_one_failure_does_not_stop_other_checks(settings):
    def bad_edgar(url, headers, timeout):
        return SimpleNamespace(status_code=403, text="Forbidden")

    deps, _ = _deps(FakeTradingClient(), http_get=bad_edgar)
    deps_attempts = settings.model_copy(update={"http_retry_attempts": 1})
    results = {r.name: r for r in run_doctor(deps_attempts, deps)}
    assert not results["sec_edgar"].ok and "403" in results["sec_edgar"].detail
    assert results["gemini"].ok and results["database"].ok and results["email_read"].ok


def test_unmigrated_database_fails(settings):
    deps, _ = _deps(FakeTradingClient(), engine=lambda url: _engine(migrated=False))
    results = {r.name: r for r in run_doctor(settings, deps)}
    assert not results["database"].ok
    assert "migrate" in results["database"].detail


def test_blocked_account_fails(settings):
    class Blocked(FakeTradingClient):
        def get_account(self):
            return SimpleNamespace(status="ACTIVE", equity="1", cash="1", trading_blocked=True, account_blocked=False)

    deps, _ = _deps(Blocked())
    results = {r.name: r for r in run_doctor(settings.model_copy(update={"http_retry_attempts": 1}), deps)}
    assert not results["alpaca_account"].ok


def test_email_read_fails_when_probe_not_found(settings):
    deps, _ = _deps(FakeTradingClient(), find_mail=lambda s, t: None)
    results = {r.name: r for r in run_doctor(settings, deps)}
    assert results["email_send"].ok and not results["email_read"].ok


def test_email_read_reports_auth_verdicts(settings):
    deps, _ = _deps(FakeTradingClient())
    results = {r.name: r for r in run_doctor(settings, deps)}
    assert "spf=pass dkim=pass dmarc=gray" in results["email_read"].detail


def test_gemini_check_reports_model_ids(settings):
    deps, _ = _deps(FakeTradingClient())
    results = {r.name: r for r in run_doctor(settings, deps)}
    assert settings.gemini_model_triage in results["gemini"].detail
    assert settings.gemini_model_decision in results["gemini"].detail


def test_broker_reader_positions_and_open_buys_only_read():
    from types import SimpleNamespace

    from anchorline.broker.alpaca import BrokerReader

    class Client:
        def __init__(self):
            self.calls = []

        def get_all_positions(self):
            self.calls.append("get_all_positions")
            return [SimpleNamespace(symbol="ACME")]

        def get_orders(self, filter=None):
            self.calls.append(("get_orders", str(filter.status)))
            return [SimpleNamespace(symbol="BETA", side=SimpleNamespace(value="buy")),
                    SimpleNamespace(symbol="ACME", side=SimpleNamespace(value="sell"))]

    c = Client()
    r = BrokerReader(c, attempts=1)
    assert {p.symbol for p in r.positions()} == {"ACME"}
    assert r.open_buy_symbols() == {"BETA"}
    assert c.calls[0] == "get_all_positions" and c.calls[1][0] == "get_orders" and "open" in c.calls[1][1].lower()
