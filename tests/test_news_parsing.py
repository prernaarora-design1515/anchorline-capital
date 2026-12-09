"""Timestamps, URLs, feeds, tickers and eligibility rules: the pure pieces."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from anchorline.news.eligibility import rule_check
from anchorline.news.feeds import MalformedFeed, parse_feed
from anchorline.news.sources.edgar import form4_event, parse_form4_xml, parse_title
from anchorline.news.tickers import CikMap, valid_symbol
from anchorline.news.timeparse import parse_timestamp
from anchorline.news.urls import canonical_url

from newshelp import FIX, TICKER_MAP

UTC = timezone.utc


# ---------------------------------------------------------------- timestamps (UTC handling)
@pytest.mark.parametrize(
    "raw, expected",
    [
        ("2026-12-08T17:29:11-05:00", datetime(2026, 12, 8, 22, 29, 11, tzinfo=UTC)),  # EDGAR Atom, ET offset
        ("2026-12-08T22:29:11.000Z", datetime(2026, 12, 8, 22, 29, 11, tzinfo=UTC)),  # Alpaca / data.sec.gov
        ("Tue, 08 Dec 2026 08:30:00 EST", datetime(2026, 12, 8, 13, 30, tzinfo=UTC)),  # BEA RSS
        ("Fri, 4 Dec 2026 21:30:00 GMT", datetime(2026, 12, 4, 21, 30, tzinfo=UTC)),  # Fed RSS
        ("Mon, 07 Dec 2026 08:30:00 EDT", datetime(2026, 12, 7, 12, 30, tzinfo=UTC)),
    ],
)
def test_timestamps_convert_to_utc(raw, expected):
    got = parse_timestamp(raw)
    assert got == expected and got.tzinfo is not None and got.utcoffset().total_seconds() == 0


@pytest.mark.parametrize("raw", [None, "", "   ", "yesterday", "2026-12-08T17:29:11", "Tue, 08 Dec 2026 08:30:00 -0000"])
def test_missing_ambiguous_or_naive_timestamps_rejected(raw):
    # A time without a zone could make stale news look fresh: refuse to guess.
    assert parse_timestamp(raw) is None


# ---------------------------------------------------------------- URLs
def test_canonical_url_collapses_variants():
    a = canonical_url("http://WWW.Benzinga.com/news/1/acme/?utm_source=x&utm_medium=y#top")
    b = canonical_url("https://www.benzinga.com/news/1/acme")
    assert a == b == "https://www.benzinga.com/news/1/acme"


def test_canonical_url_keeps_meaningful_query():
    assert canonical_url("https://x.test/a?id=5&utm_source=q") == "https://x.test/a?id=5"


# ---------------------------------------------------------------- feeds
def test_parse_real_fed_and_bea_fixtures():
    fed = parse_feed((FIX / "fed_press_all.xml").read_text(encoding="utf-8"))
    bea = parse_feed((FIX / "bea_rss.xml").read_text(encoding="utf-8"))
    assert len(fed) == 2 and fed[0].link.startswith("https://www.federalreserve.gov/newsevents/")
    assert len(bea) == 2 and bea[0].attrs.get("name") and bea[0].published.endswith("EST")


@pytest.mark.parametrize("bad", ["<html>blocked</html>", "not xml at all", '{"json": true}', ""])
def test_malformed_feed_raises(bad):
    with pytest.raises(MalformedFeed):
        parse_feed(bad)


def test_entity_expansion_attack_is_refused():
    bomb = ('<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">'
            '<!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;"><!ENTITY d "&c;&c;&c;&c;&c;&c;&c;&c;&c;&c;">'
            '<!ENTITY e "&d;&d;&d;&d;&d;&d;&d;&d;&d;&d;"><!ENTITY f "&e;&e;&e;&e;&e;&e;&e;&e;&e;&e;">'
            '<!ENTITY g "&f;&f;&f;&f;&f;&f;&f;&f;&f;&f;"><!ENTITY h "&g;&g;&g;&g;&g;&g;&g;&g;&g;&g;">]>'
            '<rss><channel><item><title>&h;</title></item></channel></rss>')
    with pytest.raises(MalformedFeed):
        parse_feed(bomb)


# ---------------------------------------------------------------- EDGAR
def test_parse_edgar_title():
    t = parse_title("8-K - Celularity Inc (0001752828) (Filer)")
    assert t == {"form": "8-K", "name": "Celularity Inc", "cik": "0001752828", "role": "Filer"}
    assert parse_title("4 - Doe Jane (999999) (Reporting)")["cik"] == "0000999999"
    assert parse_title("garbage") is None


def test_parse_form4_xml_purchase():
    x = parse_form4_xml((FIX / "form4.xml").read_text())
    assert x["issuer_symbol"] == "ACME" and x["issuer_cik"] == "0000111111"
    assert "officer" in x["owner_roles"] and "Chief Executive Officer" in x["owner_roles"]
    assert form4_event(x["transactions"]) == "insider_purchase"
    assert form4_event([{"code": "S"}]) == "insider_sale"
    assert form4_event([{"code": "M"}]) == "insider_other"


# ---------------------------------------------------------------- tickers
@pytest.mark.parametrize("sym, ok", [("AAPL", True), ("BRK.B", True), ("BF-B", True), ("A", True),
                                     ("BTCUSD", False), ("aapl", False), ("", False), (None, False),
                                     ("AAPL; DROP", False), ("123", False)])
def test_symbol_validation(sym, ok):
    assert valid_symbol(sym) is ok


def test_cik_map():
    m = CikMap.from_json(TICKER_MAP)
    assert [x.ticker for x in m.tickers_for("111111")] == ["ACME"]
    assert m.tickers_for("0000000001") == []
    with pytest.raises(ValueError):
        CikMap.from_json({"unexpected": 1})


# ---------------------------------------------------------------- eligibility rules
def _asset(**over):
    a = {"class": "us_equity", "status": "active", "tradable": True, "exchange": "NASDAQ", "name": "Acme Common Stock"}
    a.update(over)
    return a


BARS_OK = [{"c": 50.0, "v": 1_000_000}] * 20  # $50M/day


@pytest.mark.parametrize(
    "asset, bars, reason",
    [
        (None, BARS_OK, "not_found_at_alpaca"),
        (_asset(**{"class": "crypto"}), BARS_OK, "not_us_equity"),
        (_asset(status="inactive"), BARS_OK, "inactive"),
        (_asset(tradable=False), BARS_OK, "not_tradable"),
        (_asset(exchange="OTC"), BARS_OK, "otc_or_unlisted"),
        (_asset(name="Acme Warrants"), BARS_OK, "derivative_security"),
        (_asset(), BARS_OK[:5], "insufficient_price_history"),
        (_asset(), [{"c": 3.0, "v": 50_000_000}] * 20, "price_below_min"),
        (_asset(), [{"c": 20.0, "v": 100_000}] * 20, "adv_below_min"),
    ],
)
def test_eligibility_rules_reject(asset, bars, reason):
    v, _, _ = rule_check(asset, bars, 5.0, 25_000_000)
    assert v.eligible is False and v.reason == reason


def test_eligibility_rules_accept_liquid_listed_stock():
    v, close, adv = rule_check(_asset(), BARS_OK, 5.0, 25_000_000)
    assert v.eligible is True and float(close) == 50.0 and float(adv) == 50_000_000.0
