"""All ingestion sources, in run order."""

from anchorline.news.sources.alpaca_news import AlpacaNews
from anchorline.news.sources.base import FetchContext, Source
from anchorline.news.sources.edgar import Edgar8K, EdgarForm4
from anchorline.news.sources.macro import BeaReleases, BlsReleases, FedPress

ALL_SOURCES: list[type[Source]] = [Edgar8K, EdgarForm4, AlpacaNews, FedPress, BlsReleases, BeaReleases]
SOURCES_BY_KEY: dict[str, type[Source]] = {s.key: s for s in ALL_SOURCES}

__all__ = ["ALL_SOURCES", "SOURCES_BY_KEY", "FetchContext", "Source"]
