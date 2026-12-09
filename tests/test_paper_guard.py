"""Rule 1: paper account only."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from anchorline.config import PaperGuardError, WorkerSettings, assert_paper


@pytest.mark.parametrize(
    "url",
    [
        "https://paper-api.alpaca.markets",
        "https://paper-api.alpaca.markets/",
        "https://paper-api.alpaca.markets/v2",
        "  HTTPS://PAPER-API.ALPACA.MARKETS  ",
    ],
)
def test_paper_url_accepted(url):
    assert_paper(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://api.alpaca.markets",  # live
        "https://api.alpaca.markets/v2",
        "http://paper-api.alpaca.markets",  # not https
        "https://paper-api.alpaca.markets.evil.example",
        "https://broker-api.alpaca.markets",
        "",
    ],
)
def test_non_paper_url_refused(url):
    with pytest.raises(PaperGuardError):
        assert_paper(url)


def test_paper_flag_false_refused():
    with pytest.raises(PaperGuardError):
        assert_paper("https://paper-api.alpaca.markets", paper_flag=False)


def test_settings_refuse_live_url(worker_env, monkeypatch):
    monkeypatch.setenv("ALPACA_BASE_URL", "https://api.alpaca.markets")
    with pytest.raises((ValidationError, PaperGuardError)):
        WorkerSettings()


def test_doctor_stops_before_broker_when_guard_fails(settings):
    """If the guard fails, doctor must not even build a broker client."""
    from anchorline.doctor import Deps, run_doctor

    settings.alpaca_base_url = "https://api.alpaca.markets"  # bypass validation to simulate tampering

    def boom(_):
        raise AssertionError("broker client must not be built")

    results = run_doctor(settings, Deps(trading_client=boom, news_client=boom, skip={"email"}))
    assert [r.name for r in results] == ["paper_guard"]
    assert not results[0].ok


def test_build_trading_client_uses_paper(settings):
    from anchorline.broker.alpaca import build_trading_client

    client = build_trading_client(settings)
    assert str(client._base_url).rstrip("/") == "https://paper-api.alpaca.markets"
    # every request gets a timeout
    assert getattr(client._session, "_timeout", None) == settings.http_timeout_seconds
