from __future__ import annotations

import pytest

from anchorline.config import WorkerSettings

WORKER_ENV = {
    "ALPACA_BASE_URL": "https://paper-api.alpaca.markets",
    "ALPACA_API_KEY_ID": "test-key-id",
    "ALPACA_API_SECRET_KEY": "test-secret",
    "GEMINI_API_KEY": "test-gemini",
    "MAIL_TRANSPORT": "resend",
    "RESEND_API_KEY": "test-resend",
    "MAIL_ADDRESS": "system@example.test",
    "EDGAR_CONTACT_EMAIL": "ops@example.test",
    "REPORT_RECIPIENTS": "a@example.test, b@example.test",
    "DATABASE_URL": "sqlite://",
}


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch, tmp_path):
    """Tests never read the developer's real .env or environment."""
    monkeypatch.chdir(tmp_path)  # no .env here
    import os

    for k in list(os.environ):
        if k.upper() in {*WORKER_ENV, "DATABASE_URL_READONLY", "DRY_RUN", "KILL_SWITCH", "ENVIRONMENT", "GOOGLE_API_KEY", "GMAIL_APP_PASSWORD", "LLM_DAILY_BUDGET_USD"}:
            monkeypatch.delenv(k, raising=False)


@pytest.fixture
def worker_env(monkeypatch):
    for k, v in WORKER_ENV.items():
        monkeypatch.setenv(k, v)
    return WORKER_ENV


@pytest.fixture
def settings(worker_env) -> WorkerSettings:
    return WorkerSettings()


@pytest.fixture(autouse=True)
def _no_llm_overload_wait(monkeypatch):
    """The 503 retry wait (signals.llm.OVERLOAD_WAIT_S) is recorded instead of slept in tests."""
    import anchorline.signals.llm as llm_mod

    waits: list[float] = []
    monkeypatch.setattr(llm_mod, "_sleep", waits.append)
    return waits
