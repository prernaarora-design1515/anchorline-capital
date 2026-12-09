"""HTTP for ingestion: timeouts, bounded logged retries, and polite per-host rate limits."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable
from urllib.parse import urlsplit

import httpx

from anchorline.net import call_with_retry

# SEC fair-access limit is 10 requests/second; we stay at half of it.
SEC_HOSTS = ("www.sec.gov", "sec.gov", "data.sec.gov", "efts.sec.gov")
SEC_RATE_PER_SECOND = 5.0
# Alpaca: 200 requests/minute on the free market-data plan; we stay at 3/s (180/min).
ALPACA_HOSTS = ("paper-api.alpaca.markets", "data.alpaca.markets")
ALPACA_RATE_PER_SECOND = 3.0

MAX_BODY_BYTES = 5_000_000


class FetchError(RuntimeError):
    """A response we should not retry (e.g. 403/404) or a final failure."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class _Retryable(RuntimeError):
    pass


class RateLimiter:
    """Simple minimum-interval limiter (thread-safe)."""

    def __init__(self, per_second: float, clock: Callable[[], float] = time.monotonic, sleep=time.sleep):
        self.interval = 1.0 / per_second
        self._next = 0.0
        self._lock = threading.Lock()
        self._clock = clock
        self._sleep = sleep

    def wait(self) -> None:
        with self._lock:
            now = self._clock()
            if now < self._next:
                self._sleep(self._next - now)
                now = self._next
            self._next = now + self.interval


class Fetcher:
    """Wraps an httpx.Client. Tests pass a client built on httpx.MockTransport."""

    def __init__(
        self,
        *,
        user_agent: str,
        timeout: float = 15.0,
        attempts: int = 3,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.user_agent = user_agent
        self.attempts = attempts
        self._sleep = sleep
        self.client = client or httpx.Client(timeout=timeout, follow_redirects=True)
        self.sec_limiter = RateLimiter(SEC_RATE_PER_SECOND, sleep=sleep)
        self.alpaca_limiter = RateLimiter(ALPACA_RATE_PER_SECOND, sleep=sleep)
        self.requests_made = 0

    def _limit(self, url: str) -> None:
        host = (urlsplit(url).hostname or "").lower()
        if host in SEC_HOSTS:
            self.sec_limiter.wait()
        elif host in ALPACA_HOSTS:
            self.alpaca_limiter.wait()

    def get(self, url: str, *, params: dict[str, Any] | None = None, headers: dict[str, str] | None = None,
            name: str | None = None) -> httpx.Response:
        h = {"User-Agent": self.user_agent, "Accept-Encoding": "gzip, deflate"}
        h.update(headers or {})

        def once() -> httpx.Response:
            self._limit(url)
            self.requests_made += 1
            try:
                r = self.client.get(url, params=params, headers=h)
            except httpx.TransportError as e:  # timeouts, connection resets
                raise _Retryable(f"{type(e).__name__}: {e}") from e
            if r.status_code == 429 or r.status_code >= 500:
                raise _Retryable(f"HTTP {r.status_code}")
            if r.status_code >= 400:
                raise FetchError(f"HTTP {r.status_code} for {urlsplit(url).hostname}{urlsplit(url).path}", r.status_code)
            if len(r.content) > MAX_BODY_BYTES:
                raise FetchError(f"response too large ({len(r.content)} bytes)")
            return r

        try:
            return call_with_retry(name or f"http.get:{urlsplit(url).hostname}", once, attempts=self.attempts,
                                   base_delay=2.0, retry_on=(_Retryable,), sleep=self._sleep)
        except _Retryable as e:
            raise FetchError(f"gave up after {self.attempts} attempts: {e}") from e

    def get_text(self, url: str, **kw: Any) -> str:
        return self.get(url, **kw).text

    def get_json(self, url: str, **kw: Any) -> Any:
        r = self.get(url, **kw)
        try:
            return r.json()
        except ValueError as e:
            raise FetchError(f"malformed JSON from {urlsplit(url).hostname}") from e
