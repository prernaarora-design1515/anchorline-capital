"""Shared helpers for ingestion tests: a mocked internet and an in-memory database."""

from __future__ import annotations

import json
import pathlib
from datetime import datetime, timezone
from typing import Callable

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from anchorline.db.models import Base
from anchorline.news.http import Fetcher
from anchorline.news.tickers import CikMapCache

FIX = pathlib.Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)  # 10:00 ET, 20:30 IST

TICKER_MAP = {"fields": ["cik", "name", "ticker", "exchange"],
              "data": [[111111, "Acme Widgets Inc", "ACME", "NYSE"], [555555, "Penny Co", "PNNY", "OTC"]]}

INDEX_8K = """<html><table class="tableFile"><tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th></tr>
<tr><td>1</td><td>8-K</td><td><a href="/Archives/edgar/data/111111/000011111126000001/acme-8k.htm">acme-8k.htm</a></td><td>8-K</td></tr>
<tr><td>2</td><td>PRESS RELEASE</td><td><a href="/Archives/edgar/data/111111/000011111126000001/ex991.htm">ex991.htm</a></td><td>EX-99.1</td></tr>
</table></html>"""
EXHIBIT = "<html><body><p>Acme Widgets reports record fourth-quarter revenue of $1.2 billion.</p></body></html>"
FORM4_INDEX = {"directory": {"item": [{"name": "0000999999-26-000005-index.htm"}, {"name": "form4.xml"}]}}


def alpaca_news(items: list[dict], token: str | None = None) -> dict:
    return {"news": items, "next_page_token": token}


DEFAULT_NEWS = [
    {"id": 101, "headline": "Acme Widgets beats fourth-quarter estimates and raises guidance",
     "summary": "Acme reported record revenue.", "content": "<p>Acme reported record revenue.</p>",
     "created_at": "2026-12-09T13:10:00Z", "updated_at": "2026-12-09T13:10:00Z",
     "symbols": ["ACME"], "source": "benzinga", "author": "Staff",
     "url": "https://www.benzinga.com/news/26/12/101/acme-beats?utm_source=feed"},
    {"id": 102, "headline": "Acme Widgets beats fourth quarter estimates, raises guidance",
     "summary": "Shares rise premarket.", "created_at": "2026-12-09T13:20:00Z",
     "symbols": ["ACME"], "source": "benzinga", "url": "https://www.benzinga.com/news/26/12/102/acme-guidance"},
    {"id": 103, "headline": "Bitcoin climbs", "created_at": "2026-12-09T13:00:00Z", "symbols": ["BTCUSD"],
     "source": "benzinga", "url": "https://www.benzinga.com/news/26/12/103/btc"},
    {"id": 104, "headline": "Undated story", "symbols": ["ACME"], "source": "benzinga",
     "url": "https://www.benzinga.com/news/26/12/104/undated"},
]


class Internet:
    """httpx.MockTransport router. Override any route with a callable or a status code."""

    def __init__(self, news: list[dict] | None = None):
        self.calls: list[str] = []
        self.overrides: dict[str, Callable[[httpx.Request], httpx.Response] | int] = {}
        self.news = DEFAULT_NEWS if news is None else news
        self.assets = {"ACME": {"symbol": "ACME", "class": "us_equity", "status": "active", "tradable": True,
                                "exchange": "NYSE", "name": "Acme Widgets Inc. Common Stock"}}
        self.bars = {"ACME": [{"c": 40 + i * 0.1, "v": 2_000_000} for i in range(25)]}

    def key(self, req: httpx.Request) -> str:
        u = req.url
        k = f"{u.host}{u.path}"
        if u.path == "/cgi-bin/browse-edgar":
            k += "?type=" + u.params.get("type", "")
        return k

    def handler(self, req: httpx.Request) -> httpx.Response:
        k = self.key(req)
        self.calls.append(k)
        for prefix, ov in self.overrides.items():
            if k.startswith(prefix):
                return ov(req) if callable(ov) else httpx.Response(ov, text="error")
        if k == "www.sec.gov/cgi-bin/browse-edgar?type=8-K":
            if req.url.params.get("start", "0") != "0":
                return httpx.Response(200, text='<feed xmlns="http://www.w3.org/2005/Atom"></feed>')
            return httpx.Response(200, text=(FIX / "edgar_8k.atom").read_text())
        if k == "www.sec.gov/cgi-bin/browse-edgar?type=4":
            return httpx.Response(200, text=(FIX / "edgar_form4.atom").read_text())
        if k.endswith("0000111111-26-000001-index.htm"):
            return httpx.Response(200, text=INDEX_8K)
        if k.endswith("/ex991.htm"):
            return httpx.Response(200, text=EXHIBIT)
        if k.endswith("000099999926000005/index.json"):
            return httpx.Response(200, json=FORM4_INDEX)
        if k.endswith("000099999926000005/form4.xml"):
            return httpx.Response(200, text=(FIX / "form4.xml").read_text())
        if k == "www.sec.gov/files/company_tickers_exchange.json":
            return httpx.Response(200, json=TICKER_MAP)
        if k == "data.alpaca.markets/v1beta1/news":
            return httpx.Response(200, json=alpaca_news(self.news))
        if k.startswith("paper-api.alpaca.markets/v2/assets/"):
            sym = k.rsplit("/", 1)[1]
            return httpx.Response(200, json=self.assets[sym]) if sym in self.assets else httpx.Response(404, json={})
        if k == "data.alpaca.markets/v2/stocks/bars":
            syms = req.url.params.get("symbols", "").split(",")
            return httpx.Response(200, json={"bars": {s: self.bars.get(s, []) for s in syms}, "next_page_token": None})
        if k == "www.federalreserve.gov/feeds/press_all.xml":
            return httpx.Response(200, text=(FIX / "fed_press_all.xml").read_text(encoding="utf-8"))
        if k == "apps.bea.gov/rss/rss.xml":
            return httpx.Response(200, text=(FIX / "bea_rss.xml").read_text(encoding="utf-8"))
        if k.startswith("www.bls.gov/feed/"):
            return httpx.Response(200, text=BLS_ATOM)
        return httpx.Response(404, text="not mocked: " + k)

    def fetcher(self) -> Fetcher:
        client = httpx.Client(transport=httpx.MockTransport(self.handler))
        return Fetcher(user_agent="Anchorline Capital paper-trading pilot ops@example.test", client=client,
                       attempts=2, sleep=lambda s: None)


BLS_ATOM = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>BLS</title>
<entry><title>The Employment Situation - November 2026</title>
<link href="https://www.bls.gov/news.release/archives/empsit_12042026.htm"/>
<id>https://www.bls.gov/news.release/archives/empsit_12042026.htm</id>
<published>2026-12-07T08:30:00-05:00</published><summary>Payrolls rose.</summary></entry>
</feed>"""


def make_db() -> sessionmaker:
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    return sessionmaker(bind=eng, expire_on_commit=False)


def fresh_cik_cache() -> CikMapCache:
    return CikMapCache()


def dump(obj) -> str:
    return json.dumps(obj, default=str)
