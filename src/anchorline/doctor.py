"""`anchorline doctor`: prove every connection works. It places NO orders.

The broker is reached only through `BrokerReader`, which has no order methods.
Each check has a timeout, bounded retries (via BrokerReader / call_with_retry) and a logged outcome.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Callable

import httpx
from sqlalchemy import text

from anchorline.config import ALPACA_DATA_BASE_URL, PAPER_BASE_URL, WorkerSettings, assert_paper
from anchorline.log import get_logger
from anchorline.net import call_with_retry
from anchorline.timeutil import fmt_triple, utcnow

log = get_logger("anchorline.doctor")

EDGAR_ATOM_8K = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=8-K&count=10&output=atom"


@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str
    ms: int = 0


@dataclass
class Deps:
    """Factories for external clients, so tests can inject fakes."""

    trading_client: Callable[[WorkerSettings], Any] | None = None
    news_client: Callable[[WorkerSettings], Any] | None = None
    gemini_client: Callable[[WorkerSettings], Any] | None = None
    http_get: Callable[..., Any] | None = None
    engine: Callable[[str], Any] | None = None
    send_mail: Callable[..., str] | None = None
    find_mail: Callable[..., dict | None] | None = None
    skip: set[str] = field(default_factory=set)


def _run(name: str, fn: Callable[[], str]) -> CheckResult:
    t0 = time.monotonic()
    try:
        detail = fn()
        res = CheckResult(name, True, detail, int((time.monotonic() - t0) * 1000))
    except Exception as e:  # noqa: BLE001 - doctor reports, never crashes
        res = CheckResult(name, False, f"{type(e).__name__}: {str(e)[:300]}", int((time.monotonic() - t0) * 1000))
    log.info("doctor_check", check=name, ok=res.ok, ms=res.ms, detail=res.detail)
    return res


# ---------------------------------------------------------------- default factories
def _default_trading_client(s: WorkerSettings):
    from anchorline.broker.alpaca import build_trading_client

    return build_trading_client(s)


def _default_news_client(s: WorkerSettings):
    from alpaca.data.historical.news import NewsClient

    from anchorline.broker.alpaca import _TimeoutSession

    c = NewsClient(
        api_key=s.alpaca_api_key_id.get_secret_value(),
        secret_key=s.alpaca_api_secret_key.get_secret_value(),
    )
    c._session = _TimeoutSession(s.http_timeout_seconds)  # noqa: SLF001
    return c


def _default_gemini(s: WorkerSettings):
    from google import genai
    from google.genai import types

    # SDK retries are off (attempts=1); call_with_retry gives bounded, logged retries instead.
    return genai.Client(
        api_key=s.gemini_api_key.get_secret_value(),
        http_options=types.HttpOptions(
            timeout=int(s.http_timeout_seconds * 1000), retry_options=types.HttpRetryOptions(attempts=1)
        ),
    )


def _default_engine(url: str):
    from anchorline.db.engine import make_engine

    return make_engine(url)


# ---------------------------------------------------------------- checks
def run_doctor(settings: WorkerSettings, deps: Deps | None = None) -> list[CheckResult]:
    from anchorline.broker.alpaca import BrokerReader

    d = deps or Deps()
    trading_factory = d.trading_client or _default_trading_client
    news_factory = d.news_client or _default_news_client
    gemini_factory = d.gemini_client or _default_gemini
    http_get = d.http_get or httpx.get
    engine_factory = d.engine or _default_engine
    if d.send_mail is None or d.find_mail is None:
        from anchorline.email import resend_client
    send_mail = d.send_mail or resend_client.send_email
    find_mail = d.find_mail or resend_client.find_received_by_subject
    attempts = settings.http_retry_attempts
    results: list[CheckResult] = []

    def guard() -> str:
        assert_paper(settings.alpaca_base_url, paper_flag=True)
        return f"trading base URL is {PAPER_BASE_URL}"

    results.append(_run("paper_guard", guard))
    if not results[-1].ok:
        # Rule 1: never touch the broker if the guard fails.
        return results

    reader: BrokerReader | None = None

    def account() -> str:
        nonlocal reader
        reader = BrokerReader(trading_factory(settings), attempts=attempts)
        a = reader.account()
        status = str(getattr(a, "status", "?")).split(".")[-1]
        if getattr(a, "trading_blocked", False) or getattr(a, "account_blocked", False):
            raise RuntimeError(f"account blocked (status={status})")
        cfg_note = ""
        try:
            cfg = reader.account_configuration()
            cfg_note = f"; no_shorting={cfg.no_shorting} max_margin_multiplier={cfg.max_margin_multiplier}"
        except Exception as e:  # noqa: BLE001
            cfg_note = f"; configuration unreadable ({type(e).__name__})"
        return f"status={status} equity={a.equity} cash={a.cash}{cfg_note}"

    results.append(_run("alpaca_account", account))

    def clock() -> str:
        r = reader or BrokerReader(trading_factory(settings), attempts=attempts)
        c = r.clock()
        today = utcnow().date()
        days = r.calendar(today, today + timedelta(days=10))
        nxt = fmt_triple(c.next_open)
        return (
            f"is_open={c.is_open}; next_open={nxt['ist']} / {nxt['et']}; "
            f"calendar returned {len(days)} trading days in the next 10 calendar days"
        )

    results.append(_run("alpaca_clock_calendar", clock))

    def news() -> str:
        from alpaca.data.requests import NewsRequest

        nc = news_factory(settings)
        req = NewsRequest(limit=3)
        out = call_with_retry("alpaca.get_news", lambda: nc.get_news(req), attempts=attempts)
        items = out.data.get("news", []) if hasattr(out, "data") else out.get("news", [])
        if not items:
            raise RuntimeError(f"no articles returned from {ALPACA_DATA_BASE_URL}/v1beta1/news")
        first = items[0]
        return f"{len(items)} articles; latest: {getattr(first, 'headline', '')[:70]!r} ({getattr(first, 'url', '')})"

    results.append(_run("alpaca_news", news))

    def edgar() -> str:
        headers = {"User-Agent": settings.edgar_user_agent, "Accept-Encoding": "gzip, deflate"}
        r = call_with_retry(
            "edgar.atom_8k",
            lambda: http_get(EDGAR_ATOM_8K, headers=headers, timeout=settings.http_timeout_seconds),
            attempts=attempts,
            base_delay=2.0,
        )
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}")
        entries = r.text.count("<entry>")
        if entries == 0:
            raise RuntimeError("feed returned no entries")
        return f"8-K Atom feed OK, {entries} entries (User-Agent: {settings.edgar_user_agent!r})"

    results.append(_run("sec_edgar", edgar))

    def llm() -> str:
        # models.get reads model metadata only; it runs no generation (no tokens).
        client = gemini_factory(settings)
        found = []
        for model in (settings.gemini_model_triage, settings.gemini_model_decision):
            info = call_with_retry(f"gemini.models.get:{model}", lambda m=model: client.models.get(model=m), attempts=attempts)
            found.append(str(getattr(info, "name", model)).removeprefix("models/"))
        return "API key valid; models available: " + ", ".join(found) + " (no generation call)"

    results.append(_run("gemini", llm))

    def database() -> str:
        eng = engine_factory(settings.sqlalchemy_url)
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
            try:
                ver = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
            except Exception:  # noqa: BLE001
                ver = None
            hb = None
            try:
                hb = conn.execute(text("SELECT last_beat_at FROM heartbeats WHERE component='worker'")).scalar()
            except Exception:  # noqa: BLE001
                pass
        if ver is None:
            raise RuntimeError("connected, but schema not migrated (run: anchorline migrate)")
        return f"connected; schema revision {ver}; worker heartbeat {fmt_triple(hb)['ist'] if hb else 'none yet'}"

    results.append(_run("database", database))

    if "email" not in d.skip:
        token = f"anchorline-doctor-{uuid.uuid4().hex[:12]}"

        def email_send() -> str:
            eid = send_mail(
                settings,
                [settings.mail_address],
                token,
                "Automated connectivity check from the Anchorline doctor command. No action needed.",
                idempotency_key=token,
            )
            return f"sent to self via Resend from {settings.mail_address} (id {eid})"

        send_res = _run("email_send", email_send)
        results.append(send_res)

        def email_read() -> str:
            if not send_res.ok:
                raise RuntimeError("skipped: send failed")
            msg = find_mail(settings, token)
            if not msg:
                raise RuntimeError("probe message not found in Resend received mail within 60 s")
            auth = msg.get("authentication") or {}
            verdicts = " ".join(f"{k}={auth.get(k, '?')}" for k in ("spf", "dkim", "dmarc")) if auth else "authentication=null"
            return f"probe read back via Resend Receiving API; {verdicts}"

        results.append(_run("email_read", email_read))

    return results


def format_results(results: list[CheckResult]) -> str:
    width = max(len(r.name) for r in results)
    lines = [f"{'check'.ljust(width)}  result  ms      detail", "-" * (width + 60)]
    for r in results:
        lines.append(f"{r.name.ljust(width)}  {'PASS' if r.ok else 'FAIL'}    {str(r.ms).ljust(6)}  {r.detail}")
    passed = sum(r.ok for r in results)
    lines.append("-" * (width + 60))
    lines.append(f"{passed}/{len(results)} checks passed. Orders placed: 0.")
    return "\n".join(lines)
