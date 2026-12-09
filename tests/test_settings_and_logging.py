from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from anchorline.config import WebSettings, WorkerSettings, to_sqlalchemy_url


def test_worker_settings_load(settings):
    assert settings.report_recipients == ["a@example.test", "b@example.test"]
    assert settings.dry_run is True  # safe default
    assert settings.kill_switch is False
    assert str(settings.trading_start_date) == "2026-12-14"
    assert "ops@example.test" in settings.edgar_user_agent


def test_secrets_not_in_repr(settings):
    text = repr(settings) + str(settings.model_dump())
    for secret in ("test-secret", "test-gemini", "test-resend", "test-key-id"):
        assert secret not in text


def test_web_settings_need_only_readonly_url(monkeypatch):
    monkeypatch.setenv("DATABASE_URL_READONLY", "postgresql://ro:pw@host/db")
    s = WebSettings()
    assert s.sqlalchemy_url.startswith("postgresql+psycopg://")
    # The web settings class has no field that could carry broker, LLM or mail secrets.
    forbidden = ("alpaca", "gemini", "resend", "mail", "edgar")
    assert not [f for f in WebSettings.model_fields if any(x in f for x in forbidden)]


def test_web_settings_missing_url_fails():
    with pytest.raises(ValidationError):
        WebSettings()


def test_worker_settings_missing_secret_fails(worker_env, monkeypatch):
    monkeypatch.delenv("ALPACA_API_SECRET_KEY")
    with pytest.raises(ValidationError):
        WorkerSettings()


@pytest.mark.parametrize(
    "src,dst",
    [
        ("postgres://u:p@h/d", "postgresql+psycopg://u:p@h/d"),
        ("postgresql://u:p@h/d?sslmode=require", "postgresql+psycopg://u:p@h/d?sslmode=require"),
        ("sqlite://", "sqlite://"),
    ],
)
def test_url_driver(src, dst):
    assert to_sqlalchemy_url(src) == dst


def test_log_masks_secrets(capsys):
    from anchorline.log import configure_logging, get_logger

    configure_logging("INFO")
    get_logger("t").info("evt", api_key="sk-live-123", note="postgresql://user:hunter2@host/db")
    out = capsys.readouterr().out.strip().splitlines()[-1]
    rec = json.loads(out)
    assert rec["api_key"] == "***"
    assert "hunter2" not in out


def test_ingest_settings_need_no_llm_mail_or_broker_keys(monkeypatch):
    from anchorline.config import IngestSettings

    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("EDGAR_CONTACT_EMAIL", "ops@example.test")
    s = IngestSettings()
    assert not s.has_alpaca_keys
    assert s.edgar_user_agent == "Anchorline Capital paper-trading pilot ops@example.test"


def test_ingest_settings_still_paper_only(monkeypatch):
    from anchorline.config import IngestSettings, PaperGuardError

    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("EDGAR_CONTACT_EMAIL", "ops@example.test")
    monkeypatch.setenv("ALPACA_BASE_URL", "https://api.alpaca.markets")
    with pytest.raises((PaperGuardError, ValidationError)):
        IngestSettings()
