"""Ticker mapping: SEC CIK -> ticker, and symbol sanity checks."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass

from anchorline.news.http import Fetcher

CIK_MAP_URL = "https://www.sec.gov/files/company_tickers_exchange.json"
# Common US listed-equity symbols: 1-5 letters, optionally a class suffix like BRK.B / BF-B.
SYMBOL_RE = re.compile(r"^[A-Z]{1,5}([.-][A-Z]{1,2})?$")


def valid_symbol(sym: str | None) -> bool:
    return bool(sym) and bool(SYMBOL_RE.match(sym))


@dataclass(frozen=True)
class Listing:
    ticker: str
    exchange: str | None
    name: str | None


class CikMap:
    """CIK -> listings, from SEC's company_tickers_exchange.json (SEC does not guarantee accuracy)."""

    def __init__(self, by_cik: dict[str, list[Listing]]):
        self.by_cik = by_cik

    @classmethod
    def from_json(cls, data: dict) -> CikMap:
        fields = data.get("fields") or []
        rows = data.get("data")
        if not isinstance(rows, list) or not {"cik", "ticker"} <= set(fields):
            raise ValueError("unexpected company_tickers_exchange.json shape")
        i_cik, i_tic = fields.index("cik"), fields.index("ticker")
        i_ex = fields.index("exchange") if "exchange" in fields else None
        i_nm = fields.index("name") if "name" in fields else None
        out: dict[str, list[Listing]] = {}
        for r in rows:
            try:
                cik = str(int(r[i_cik])).zfill(10)
                tic = str(r[i_tic]).upper().strip()
            except (TypeError, ValueError, IndexError):
                continue
            out.setdefault(cik, []).append(
                Listing(tic, r[i_ex] if i_ex is not None else None, r[i_nm] if i_nm is not None else None)
            )
        return cls(out)

    def tickers_for(self, cik: str) -> list[Listing]:
        return self.by_cik.get(str(int(cik)).zfill(10), [])


class CikMapCache:
    """Downloads the map at most once per `ttl` seconds per process."""

    def __init__(self, ttl: float = 24 * 3600):
        self.ttl = ttl
        self._map: CikMap | None = None
        self._at = 0.0

    def get(self, fetcher: Fetcher) -> CikMap:
        if self._map is None or time.monotonic() - self._at > self.ttl:
            self._map = CikMap.from_json(fetcher.get_json(CIK_MAP_URL, name="sec.company_tickers"))
            self._at = time.monotonic()
        return self._map


CIK_CACHE = CikMapCache()
