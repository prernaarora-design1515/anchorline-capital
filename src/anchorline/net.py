"""Bounded retries with a logged outcome for every external call."""

from __future__ import annotations

import time
from typing import Callable, TypeVar

from anchorline.log import get_logger

T = TypeVar("T")
log = get_logger("anchorline.net")


def call_with_retry(
    name: str,
    fn: Callable[[], T],
    *,
    attempts: int = 3,
    base_delay: float = 1.0,
    retry_on: tuple[type[BaseException], ...] = (Exception,),
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Run fn up to `attempts` times with exponential backoff. Logs every outcome.

    The caller is responsible for giving fn its own timeout.
    """
    last: BaseException | None = None
    for i in range(1, attempts + 1):
        t0 = time.monotonic()
        try:
            out = fn()
            log.info("external_call", call=name, attempt=i, ok=True, ms=int((time.monotonic() - t0) * 1000))
            return out
        except retry_on as e:  # noqa: PERF203
            last = e
            log.warning(
                "external_call",
                call=name,
                attempt=i,
                ok=False,
                error=type(e).__name__,
                detail=str(e)[:300],
                ms=int((time.monotonic() - t0) * 1000),
            )
            if i < attempts:
                sleep(base_delay * (2 ** (i - 1)))
    assert last is not None
    raise last
