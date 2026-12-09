"""End-to-end ingestion against a mocked internet and an in-memory database."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import func, select

from anchorline.config import IngestSettings
from anchorline.db.models import Instrument, NewsItem, NewsItemTicker, SourceFetchRun
from anchorline.db.models import Source as SourceRow
from anchorline.news.ingest import run_ingest

from newshelp import NOW, Internet, fresh_cik_cache, make_db


@pytest.fixture
def ingest_env(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("EDGAR_CONTACT_EMAIL", "ops@example.test")


@pytest.fixture
def no_keys(ingest_env) -> IngestSettings:
    return IngestSettings()


@pytest.fixture
def with_keys(ingest_env, monkeypatch) -> IngestSettings:
    monkeypatch.setenv("ALPACA_API_KEY_ID", "k")
    monkeypatch.setenv("ALPACA_API_SECRET_KEY", "s")
    return IngestSettings()


def run(sf, settings, net, **kw):
    return {r.key: r for r in run_ingest(sf, settings, fetcher=net.fetcher(), now=NOW, force=True,
                                         cik_cache=fresh_cik_cache(), **kw)}


def items(sf, **where):
    with sf() as s:
        q = select(NewsItem)
        for k, v in where.items():
            q = q.where(getattr(NewsItem, k) == v)
        return s.scalars(q).all()


def source_id(sf, key):
    with sf() as s:
        return s.scalar(select(SourceRow.id).where(SourceRow.key == key))


# ---------------------------------------------------------------- happy path
def test_full_ingest_with_keys(with_keys):
    sf, net = make_db(), Internet()
    reps = run(sf, with_keys, net)
    assert {k: r.status for k, r in reps.items()} == {
        "sec_8k": "ok", "sec_form4": "ok", "alpaca_benzinga": "ok", "fed_press": "ok",
        "bls_releases": "ok", "bea_releases": "ok"}
    acme_8k = items(sf, external_id="0000111111-26-000001")[0]
    assert acme_8k.status == "accepted" and acme_8k.event_type == "earnings"
    assert acme_8k.tickers == {"symbols": ["ACME"]}
    assert "record fourth-quarter revenue" in acme_8k.body  # EX-99.1 press release text
    assert acme_8k.meta["exhibit_url"].endswith("/ex991.htm")
    assert acme_8k.raw["format"] == "atom" and "<entry" in acme_8k.raw["entry"]  # what the AI will see is auditable
    f4 = items(sf, source_id=source_id(sf, "sec_form4"))
    assert len(f4) == 1  # Reporting + Issuer pair became one item
    assert f4[0].event_type == "insider_purchase" and "bought 10,000 shares" in f4[0].headline
    with sf() as s:
        t = s.scalars(select(NewsItemTicker).where(NewsItemTicker.symbol == "ACME")).all()
        assert t and all(x.eligible is True for x in t)
        inst = s.scalar(select(Instrument).where(Instrument.symbol == "ACME"))
        assert inst.eligible is True and inst.exchange == "NYSE" and float(inst.adv20_usd) > 25_000_000
    # No order endpoint was ever called: only assets, bars and news on Alpaca.
    assert not [c for c in net.calls if "/v2/orders" in c or "/v2/positions" in c]


def test_without_keys_alpaca_is_skipped_and_tickers_unverified(no_keys):
    sf, net = make_db(), Internet()
    reps = run(sf, no_keys, net)
    assert reps["alpaca_benzinga"].status == "skipped" and "no Alpaca credentials" in reps["alpaca_benzinga"].error
    assert reps["sec_8k"].status == "ok"
    with sf() as s:
        t = s.scalars(select(NewsItemTicker).where(NewsItemTicker.symbol == "ACME")).all()
        assert t and all(x.eligible is None and x.ineligible_reason == "unverified" for x in t)
        run_row = s.scalar(select(SourceFetchRun).where(SourceFetchRun.source_id == source_id(sf, "alpaca_benzinga")))
        assert run_row.skipped is True
    assert not [c for c in net.calls if "alpaca.markets" in c]


# ---------------------------------------------------------------- staleness and timestamps
def test_stale_and_untimed_items_are_rejected_with_reason(with_keys):
    sf, net = make_db(), Internet()
    reps = run(sf, with_keys, net)
    old = items(sf, external_id="0000333333-26-000002")[0]
    assert old.status == "rejected" and old.reject_reason == "stale"
    undated = items(sf, external_id="104")[0]
    assert undated.status == "rejected" and undated.reject_reason == "no_timestamp" and undated.published_at is None
    assert reps["fed_press"].reject_reasons == {"stale": 2}  # Fed fixture items are from 4 Dec
    assert reps["bea_releases"].new == 1 and reps["bea_releases"].reject_reasons == {"stale": 1}


def test_future_timestamp_rejected(with_keys):
    sf = make_db()
    net = Internet(news=[{"id": 9, "headline": "From the future", "created_at": "2026-12-10T15:00:00Z",
                          "symbols": ["ACME"], "url": "https://www.benzinga.com/x/9"}])
    run(sf, with_keys, net, only=["alpaca_benzinga"])
    assert items(sf, external_id="9")[0].reject_reason == "future_timestamp"


def test_published_times_stored_in_utc(with_keys):
    sf, net = make_db(), Internet()
    run(sf, with_keys, net)
    it = items(sf, external_id="0000111111-26-000001")[0]
    assert it.published_at_raw == "2026-12-09T08:05:00-05:00"
    assert it.published_at.replace(tzinfo=None).isoformat() == "2026-12-09T13:05:00"


# ---------------------------------------------------------------- tickers
def test_invalid_and_unlisted_tickers(with_keys):
    sf, net = make_db(), Internet()
    run(sf, with_keys, net)
    btc = items(sf, external_id="103")[0]
    assert btc.status == "rejected" and btc.reject_reason == "no_listed_ticker"
    assert btc.meta["dropped_symbols"] == ["BTCUSD"]
    quiet = items(sf, external_id="0000222222-26-000009")[0]  # CIK not in SEC ticker map
    assert quiet.status == "rejected" and quiet.reject_reason == "no_listed_ticker"


def test_ineligible_ticker_recorded(with_keys):
    sf = make_db()
    net = Internet(news=[{"id": 7, "headline": "Penny Co soars", "created_at": "2026-12-09T14:00:00Z",
                          "symbols": ["PNNY"], "url": "https://www.benzinga.com/x/7"}])
    net.assets["PNNY"] = {"class": "us_equity", "status": "active", "tradable": True, "exchange": "OTC", "name": "Penny"}
    run(sf, with_keys, net, only=["alpaca_benzinga"])
    with sf() as s:
        t = s.scalar(select(NewsItemTicker).where(NewsItemTicker.symbol == "PNNY"))
        assert t.eligible is False and t.ineligible_reason == "otc_or_unlisted"


# ---------------------------------------------------------------- dedup
def test_rerun_creates_no_duplicates(with_keys):
    sf = make_db()
    run(sf, with_keys, Internet())
    with sf() as s:
        n1 = s.scalar(select(func.count()).select_from(NewsItem))
        t1 = s.scalar(select(func.count()).select_from(NewsItemTicker))
    reps = run(sf, with_keys, Internet())
    with sf() as s:
        assert s.scalar(select(func.count()).select_from(NewsItem)) == n1
        assert s.scalar(select(func.count()).select_from(NewsItemTicker)) == t1
    assert all(r.new == 0 and r.rejected == 0 for r in reps.values() if r.status == "ok")
    assert sum(r.dup for r in reps.values()) > 0


def test_second_run_skips_detail_requests_for_known_filings(with_keys):
    sf = make_db()
    run(sf, with_keys, Internet())
    net2 = Internet()
    run(sf, with_keys, net2)
    assert not [c for c in net2.calls if c.endswith(("ex991.htm", "form4.xml", "index.json"))]


def test_similar_headlines_from_one_source_share_a_group_and_keep_both_urls(with_keys):
    sf, net = make_db(), Internet()
    run(sf, with_keys, net, only=["alpaca_benzinga"])
    a, b = items(sf, external_id="101")[0], items(sf, external_id="102")[0]
    assert a.dedup_group == b.dedup_group and a.url != b.url


def test_same_story_across_sources_is_grouped(with_keys):
    sf = make_db()
    net = Internet(news=[{
        "id": 201, "headline": "Acme posts results; see SEC filing",
        "content": "Filing: https://www.sec.gov/Archives/edgar/data/111111/000011111126000001/0000111111-26-000001-index.htm",
        "created_at": "2026-12-09T13:30:00Z", "symbols": ["ACME"], "url": "https://www.benzinga.com/x/201"}])
    run(sf, with_keys, net, only=["sec_8k", "alpaca_benzinga"])
    filing = items(sf, external_id="0000111111-26-000001")[0]
    news = items(sf, external_id="201")[0]
    assert filing.dedup_group == news.dedup_group
    with sf() as s:
        urls = s.scalars(select(NewsItem.url).where(NewsItem.dedup_group == filing.dedup_group)).all()
    assert set(urls) == {filing.url, news.url}


def test_different_events_same_ticker_stay_separate(with_keys):
    sf, net = make_db(), Internet()
    run(sf, with_keys, net, only=["sec_8k", "sec_form4"])
    earnings = items(sf, external_id="0000111111-26-000001")[0]
    insider = items(sf, external_id="0000999999-26-000005")[0]
    assert earnings.dedup_group != insider.dedup_group


def test_tracking_parameter_url_variant_is_a_duplicate(with_keys):
    sf = make_db()
    first = [{"id": 301, "headline": "Acme story", "created_at": "2026-12-09T13:00:00Z", "symbols": ["ACME"],
              "url": "https://www.benzinga.com/x/301?utm_source=a"}]
    again = [{"id": 302, "headline": "Acme story", "created_at": "2026-12-09T13:00:00Z", "symbols": ["ACME"],
              "url": "http://www.benzinga.com/x/301/?utm_campaign=b#comments"}]
    run(sf, with_keys, Internet(news=first), only=["alpaca_benzinga"])
    reps = run(sf, with_keys, Internet(news=again), only=["alpaca_benzinga"])
    assert reps["alpaca_benzinga"].dup == 1 and len(items(sf)) == 1


# ---------------------------------------------------------------- failures are isolated
@pytest.mark.parametrize("failure", [500, 403, "timeout", "garbage"])
def test_one_failing_source_does_not_stop_the_others(with_keys, failure):
    sf, net = make_db(), Internet()

    def broken(req):
        if failure == "timeout":
            raise httpx.ReadTimeout("simulated timeout", request=req)
        if failure == "garbage":
            return httpx.Response(200, text="<html>Request Rate Threshold Exceeded</html>")
        return httpx.Response(failure, text="nope")

    net.overrides["www.sec.gov/cgi-bin/browse-edgar?type=8-K"] = broken
    reps = run(sf, with_keys, net)
    assert reps["sec_8k"].status == "failed" and reps["sec_8k"].error
    assert all(reps[k].status == "ok" for k in ("sec_form4", "alpaca_benzinga", "fed_press", "bls_releases", "bea_releases"))
    assert items(sf, external_id="101")  # other sources stored their items
    with sf() as s:
        row = s.scalar(select(SourceRow).where(SourceRow.key == "sec_8k"))
        assert row.consecutive_failures == 1 and row.last_error and row.last_ok_at is None
        runs = s.scalars(select(SourceFetchRun).where(SourceFetchRun.source_id == row.id)).all()
        assert len(runs) == 1 and runs[0].ok is False


def test_malformed_alpaca_json_fails_only_that_source(with_keys):
    sf, net = make_db(), Internet()
    net.overrides["data.alpaca.markets/v1beta1/news"] = lambda req: httpx.Response(200, json={"unexpected": []})
    reps = run(sf, with_keys, net)
    assert reps["alpaca_benzinga"].status == "failed" and "malformed" in reps["alpaca_benzinga"].error
    assert reps["sec_8k"].status == "ok"


def test_malformed_single_entries_are_skipped_and_counted(with_keys):
    sf = make_db()
    net = Internet(news=[{"id": None, "headline": "x"}, {"id": 5, "headline": "", "url": "https://b.test/5"},
                         {"id": 6, "headline": "ok", "url": "javascript:alert(1)"}, "not-a-dict",
                         {"id": 8, "headline": "Fine", "created_at": "2026-12-09T14:00:00Z",
                          "symbols": ["ACME"], "url": "https://www.benzinga.com/x/8"}])
    reps = run(sf, with_keys, net, only=["alpaca_benzinga"])
    assert reps["alpaca_benzinga"].malformed == 4 and reps["alpaca_benzinga"].new == 1
    assert reps["sec_8k"].malformed == 0 if "sec_8k" in reps else True


def test_edgar_malformed_entry_counted(with_keys):
    sf, net = make_db(), Internet()
    reps = run(sf, with_keys, net, only=["sec_8k"])
    assert reps["sec_8k"].malformed == 1  # the entry whose title does not match the EDGAR pattern


def test_exhibit_failure_keeps_the_filing(with_keys):
    sf, net = make_db(), Internet()
    net.overrides["www.sec.gov/Archives/edgar/data/111111/000011111126000001/ex991"] = 500
    run(sf, with_keys, net, only=["sec_8k"])
    it = items(sf, external_id="0000111111-26-000001")[0]
    assert it.status == "accepted" and it.body is None and "exhibit_error" in it.meta


def test_cik_map_failure_fails_edgar_not_others(with_keys):
    sf, net = make_db(), Internet()
    net.overrides["www.sec.gov/files/company_tickers_exchange.json"] = 503
    reps = run(sf, with_keys, net)
    assert reps["sec_8k"].status == "failed" and reps["alpaca_benzinga"].status == "ok"
    # Nothing half-stored for the failed source: it will be retried next run.
    assert not items(sf, source_id=source_id(sf, "sec_8k"))


def test_recovery_resets_failure_count(with_keys):
    sf, net = make_db(), Internet()
    net.overrides["apps.bea.gov"] = 500
    run(sf, with_keys, net, only=["bea_releases"])
    run(sf, with_keys, Internet(), only=["bea_releases"])
    with sf() as s:
        row = s.scalar(select(SourceRow).where(SourceRow.key == "bea_releases"))
        assert row.consecutive_failures == 0 and row.last_ok_at is not None and row.last_items_new == 1


# ---------------------------------------------------------------- source rows and trust
def test_sources_seeded_with_trust_and_score_not_overwritten(with_keys):
    sf = make_db()
    run(sf, with_keys, Internet(), only=["fed_press"])
    with sf() as s:
        rows = {r.key: r for r in s.scalars(select(SourceRow)).all()}
        assert float(rows["sec_8k"].trust_prior) == 0.90 and float(rows["alpaca_benzinga"].trust_prior) == 0.60
        assert all(r.trust_reason for r in rows.values())
        rows["alpaca_benzinga"].trust_score = 0.42  # pretend M7 learned this
        s.commit()
    run(sf, with_keys, Internet(), only=["fed_press"])
    with sf() as s:
        assert float(s.scalar(select(SourceRow.trust_score).where(SourceRow.key == "alpaca_benzinga"))) == 0.42


def test_polling_interval_respected_without_force(with_keys):
    sf = make_db()
    run_ingest(sf, with_keys, fetcher=Internet().fetcher(), now=NOW, only=["bea_releases"], cik_cache=fresh_cik_cache())
    net = Internet()
    reps = run_ingest(sf, with_keys, fetcher=net.fetcher(), now=NOW, only=["bea_releases"], cik_cache=fresh_cik_cache())
    assert reps[0].status == "skipped" and "next poll" in reps[0].error and net.calls == []


def test_news_package_has_no_order_code():
    import pathlib

    src = pathlib.Path(__file__).resolve().parents[1] / "src" / "anchorline" / "news"
    text = "\n".join(p.read_text() for p in src.rglob("*.py"))
    for word in ("submit_order", "/v2/orders", "close_position", "TradingClient"):
        assert word not in text


def test_detail_cap_defers_instead_of_storing_half_parsed(with_keys, monkeypatch):
    import anchorline.news.sources.edgar as edgar

    sf = make_db()
    monkeypatch.setattr(edgar, "MAX_DETAIL_FETCHES", 0)
    reps = run(sf, with_keys, Internet(), only=["sec_form4", "sec_8k"])
    assert reps["sec_form4"].deferred == 1 and reps["sec_form4"].new == 0
    assert reps["sec_8k"].deferred == 1  # the earnings 8-K waits for its exhibit
    assert not items(sf, external_id="0000999999-26-000005")
    monkeypatch.setattr(edgar, "MAX_DETAIL_FETCHES", 40)
    run(sf, with_keys, Internet(), only=["sec_form4", "sec_8k"])
    assert items(sf, external_id="0000999999-26-000005")[0].event_type == "insider_purchase"
    assert items(sf, external_id="0000111111-26-000001")[0].body


def test_similar_filings_by_different_insiders_stay_separate(with_keys):
    from datetime import timedelta

    from anchorline.news.dedup import content_hash, find_group

    sf = make_db()
    run(sf, with_keys, Internet(), only=["fed_press"])  # seeds the source rows
    f4 = source_id(sf, "sec_form4")
    bz = source_id(sf, "alpaca_benzinga")
    with sf() as s:
        def add(src, ext, headline, minutes):
            ni = NewsItem(source_id=src, external_id=ext, url=f"https://x.test/{ext}", canonical_url=f"https://x.test/{ext}",
                          headline=headline, published_at=NOW - timedelta(minutes=minutes), tickers={"symbols": ["TSM"]},
                          status="accepted", scope="company", content_hash=content_hash(headline, ext, None))
            s.add(ni)
            s.flush()
            s.add(NewsItemTicker(news_item_id=ni.id, symbol="TSM"))
            s.flush()
            return ni

        a = add(f4, "0001-26-000001", "Chen Pei (officer, VP) bought 48 shares of TSMC [TSM] at ~$70.14 (Form 4)", 30)
        a.dedup_group = f"g{a.id}"
        b = add(f4, "0001-26-000002", "Chuang Juiping (officer, VP) bought 51 shares of TSMC [TSM] at ~$70.14 (Form 4)", 20)
        assert find_group(s, b, ["TSM"], is_filing=True) is None  # two filings: two events
        n = add(bz, "777", "Chen Pei officer bought 48 shares of TSMC TSM at 70.14 Form 4", 10)
        assert find_group(s, n, ["TSM"], is_filing=False) == a.dedup_group  # news about a filing still links


def test_deferred_filings_on_later_pages_are_picked_up(with_keys, monkeypatch):
    """Page 1 fully stored, page 2 still holds a deferred filing: the next run must reach it."""
    import anchorline.news.sources.edgar as edgar
    from newshelp import FIX

    monkeypatch.setattr(edgar, "PAGE_SIZE", 2)  # fixture has 4 entries -> 2 pages
    sf, net = make_db(), Internet()
    page = (FIX / "edgar_8k.atom").read_text()
    head, rest = page.split("<entry>", 1)
    entries = ["<entry>" + e for e in rest.split("<entry>")]
    entries[-1] = entries[-1].replace("</feed>", "")

    def paged(req):
        start = int(req.url.params.get("start", "0"))
        chunk = entries[start:start + 2]
        return httpx.Response(200, text=head + "".join(chunk) + "</feed>")

    net.overrides["www.sec.gov/cgi-bin/browse-edgar?type=8-K"] = paged
    monkeypatch.setattr(edgar, "MAX_DETAIL_FETCHES", 0)
    run(sf, with_keys, net, only=["sec_8k"])  # page 1: Acme deferred, Quiet stored (no exhibit needed)
    assert not items(sf, external_id="0000111111-26-000001")
    monkeypatch.setattr(edgar, "MAX_DETAIL_FETCHES", 40)
    run(sf, with_keys, net, only=["sec_8k"])
    assert items(sf, external_id="0000111111-26-000001")[0].body


# ---------------------------------------------------------------- free-plan bars feed fallback
def _checker(with_keys, net):
    from datetime import date

    from anchorline.news.eligibility import EligibilityChecker

    sf = make_db()
    return EligibilityChecker(with_keys, net.fetcher(), sf(), date(2026, 12, 9), NOW)


def test_bars_fall_back_to_delayed_sip_never_iex(with_keys):
    net = Internet()
    feeds = []

    def bars(req):
        f = req.url.params.get("feed")
        feeds.append(f)
        if f == "sip":
            return httpx.Response(403, json={"message": "subscription does not permit querying recent SIP data"})
        syms = req.url.params.get("symbols", "").split(",")
        return httpx.Response(200, json={"bars": {s: net.bars.get(s, []) for s in syms}, "next_page_token": None})

    net.overrides["data.alpaca.markets/v2/stocks/bars"] = bars
    v = _checker(with_keys, net).check({"ACME"})
    assert v["ACME"].eligible is True
    assert feeds == ["sip", "delayed_sip"] and "iex" not in feeds


def test_bars_refused_on_every_consolidated_feed_raises(with_keys):
    from anchorline.news.http import FetchError

    net = Internet()
    net.overrides["data.alpaca.markets/v2/stocks/bars"] = 403
    with pytest.raises(FetchError):
        _checker(with_keys, net).check({"ACME"})
