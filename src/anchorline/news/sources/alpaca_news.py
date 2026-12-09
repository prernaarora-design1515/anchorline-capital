"""Alpaca News API (Benzinga). Needs Alpaca keys; skipped (not failed) without them.

GET https://data.alpaca.markets/v1beta1/news  (docs.alpaca.markets/reference/news-3)
"""

from __future__ import annotations

from anchorline.config import ALPACA_DATA_BASE_URL
from anchorline.news.feeds import strip_html
from anchorline.news.models import FetchResult, RawItem
from anchorline.news.sources.base import FetchContext, Source
from anchorline.news.timeparse import parse_timestamp
from anchorline.news.urls import is_public_http_url

NEWS_URL = f"{ALPACA_DATA_BASE_URL}/v1beta1/news"
MAX_PAGES = 5


def alpaca_headers(settings) -> dict[str, str]:
    return {
        "APCA-API-KEY-ID": settings.alpaca_api_key_id.get_secret_value(),
        "APCA-API-SECRET-KEY": settings.alpaca_api_secret_key.get_secret_value(),
    }


class AlpacaNews(Source):
    key = "alpaca_benzinga"
    name = "Alpaca News API (Benzinga)"
    kind = "news_api"
    base_url = NEWS_URL
    trust_prior = 0.60
    trust_reason = ("Secondary aggregator (Benzinga). Fast and ticker-tagged, but rewrites and rumours "
                    "happen; trust must be earned through outcomes (M7).")
    needs_alpaca_keys = True
    min_interval_seconds = 60

    def fetch(self, ctx: FetchContext) -> FetchResult:
        headers = alpaca_headers(ctx.settings)
        res = FetchResult()
        token = None
        for _ in range(MAX_PAGES):
            params = {"start": ctx.since.strftime("%Y-%m-%dT%H:%M:%SZ"), "limit": "50", "sort": "desc",
                      "include_content": "true"}
            if token:
                params["page_token"] = token
            data = ctx.fetcher.get_json(NEWS_URL, params=params, headers=headers, name="alpaca.news")
            if not isinstance(data, dict) or not isinstance(data.get("news"), list):
                raise ValueError("malformed Alpaca news response (no 'news' list)")
            for n in data["news"]:
                ok = isinstance(n, dict) and n.get("id") is not None and n.get("headline") and is_public_http_url(n.get("url"))
                if not ok:
                    res.malformed += 1
                    continue
                res.items.append(
                    RawItem(
                        source_key=self.key, external_id=str(n["id"]), url=n["url"],
                        headline=strip_html(n["headline"], 1000) or n["headline"],
                        summary=strip_html(n.get("summary"), 4000), body=strip_html(n.get("content"), 20_000),
                        published_raw=n.get("created_at"), published_at=parse_timestamp(n.get("created_at")),
                        tickers=[str(x).upper() for x in (n.get("symbols") or [])],
                        event_type="news", scope="company",
                        meta={"author": n.get("author"), "provider": n.get("source"), "updated_at": n.get("updated_at")},
                        raw={"format": "json", "item": {k: v for k, v in n.items() if k != "content"},
                             "content_chars": len(n.get("content") or "")},
                    )
                )
            token = data.get("next_page_token")
            if not token:
                break
        return res
