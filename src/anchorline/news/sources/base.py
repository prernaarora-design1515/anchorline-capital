"""What every source looks like to the ingestion orchestrator."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, ClassVar

from anchorline.config import IngestSettings
from anchorline.news.http import Fetcher
from anchorline.news.models import FetchResult


@dataclass
class FetchContext:
    settings: IngestSettings
    fetcher: Fetcher
    now: datetime
    since: datetime
    # Returns True if (source_key, external_id) is already stored: lets sources skip detail requests.
    known: Callable[[str, str], bool] = field(default=lambda k, e: False)


class Source:
    key: ClassVar[str]
    name: ClassVar[str]
    kind: ClassVar[str]  # news_api | filing | macro
    base_url: ClassVar[str]
    trust_prior: ClassVar[float]
    trust_reason: ClassVar[str]
    needs_alpaca_keys: ClassVar[bool] = False
    min_interval_seconds: ClassVar[int] = 60

    def fetch(self, ctx: FetchContext) -> FetchResult:  # pragma: no cover - interface
        raise NotImplementedError
