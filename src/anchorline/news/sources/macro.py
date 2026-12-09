"""Official macro sources: Federal Reserve, BLS, BEA. No tickers; scope=macro, context for M2."""

from __future__ import annotations

import re
from typing import ClassVar

from anchorline.news.feeds import FeedEntry, MalformedFeed, parse_feed, strip_html
from anchorline.news.models import FetchResult, RawItem
from anchorline.news.sources.base import FetchContext, Source
from anchorline.news.timeparse import parse_timestamp
from anchorline.news.urls import canonical_url, is_public_http_url


class _FeedSource(Source):
    feeds: ClassVar[tuple[str, ...]]
    kind = "macro"
    min_interval_seconds = 15 * 60  # BLS blocks "excessive" robots; official sources change rarely

    def event_type(self, e: FeedEntry) -> str:
        return "macro_other"

    def fetch(self, ctx: FetchContext) -> FetchResult:
        out = FetchResult()
        errors = []
        for url in self.feeds:
            try:
                entries = parse_feed(ctx.fetcher.get_text(url, name=f"{self.key}.feed"))
            except MalformedFeed:
                raise
            except Exception as e:  # noqa: BLE001 - one sub-feed failing must not hide the others
                errors.append(f"{url}: {e}")
                continue
            for e in entries:
                if not e.title or not is_public_http_url(e.link):
                    out.malformed += 1
                    continue
                link = e.link.strip()
                out.items.append(
                    RawItem(
                        source_key=self.key,
                        external_id=canonical_url(e.guid if is_public_http_url(e.guid) else link),
                        url=link,
                        headline=strip_html(e.title, 1000) or e.title,
                        summary=strip_html(e.summary, 4000),
                        published_raw=e.published,
                        published_at=parse_timestamp(e.published),
                        event_type=self.event_type(e),
                        scope="macro",
                        meta={"categories": e.categories, **({"feed_item_name": e.attrs["name"]} if "name" in e.attrs else {}), "feed": url},
                        raw={"format": "xml", "entry": e.xml},
                    )
                )
        if errors and len(errors) == len(self.feeds):
            raise RuntimeError("; ".join(errors)[:500])
        if errors:
            out.malformed += len(errors)
        return out


class FedPress(_FeedSource):
    key = "fed_press"
    name = "Federal Reserve Board press releases"
    base_url = "https://www.federalreserve.gov/feeds/feeds.htm"
    feeds = ("https://www.federalreserve.gov/feeds/press_all.xml",)
    trust_prior = 0.95
    trust_reason = "Official primary source (Federal Reserve Board). Macro context only: no tickers."

    def event_type(self, e: FeedEntry) -> str:
        cats = " ".join(e.categories).lower()
        if "monetary" in cats:
            return "fed_monetary_policy"
        if "enforcement" in cats:
            return "fed_enforcement"
        return "fed_other"


class BlsReleases(_FeedSource):
    key = "bls_releases"
    name = "Bureau of Labor Statistics releases"
    base_url = "https://www.bls.gov/feed/"
    feeds = (
        "https://www.bls.gov/feed/empsit.rss",
        "https://www.bls.gov/feed/cpi.rss",
        "https://www.bls.gov/feed/ppi.rss",
        "https://www.bls.gov/feed/jolts.rss",
    )
    trust_prior = 0.95
    trust_reason = "Official primary source (BLS): jobs, CPI, PPI, JOLTS. Macro context only."

    def event_type(self, e: FeedEntry) -> str:
        t = (e.title or "").lower()
        for key, ev in (("employment situation", "macro_jobs"), ("consumer price", "macro_cpi"),
                        ("producer price", "macro_ppi"), ("job openings", "macro_jolts")):
            if key in t:
                return ev
        return "macro_other"


class BeaReleases(_FeedSource):
    key = "bea_releases"
    name = "Bureau of Economic Analysis releases"
    base_url = "https://www.bea.gov/news"
    feeds = ("https://apps.bea.gov/rss/rss.xml",)
    trust_prior = 0.95
    trust_reason = "Official primary source (BEA): GDP, PCE, trade. Macro context only."

    def event_type(self, e: FeedEntry) -> str:
        t = f"{e.attrs.get('name', '')} {e.title or ''}".lower()
        if re.search(r"\bgdp\b|gross domestic product", t):
            return "macro_gdp"
        if "personal income" in t or "pce" in t:
            return "macro_pce"
        if "trade" in t:
            return "macro_trade"
        return "macro_other"
