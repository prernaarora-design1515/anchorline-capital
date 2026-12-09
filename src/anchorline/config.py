"""Typed settings loaded from environment variables.

Two separate settings classes on purpose:
- WebSettings: what the Vercel dashboard may see (a read-only DB URL, nothing else).
- WorkerSettings: broker, LLM, mailbox and read/write DB secrets for the worker only.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# Rule 1. Hard-coded; no env var, policy row or email can change it.
PAPER_BASE_URL = "https://paper-api.alpaca.markets"
ALPACA_DATA_BASE_URL = "https://data.alpaca.markets"

# Only authenticated mail from this address can change pilot conditions (enforced in M6).
AUTHORISED_SENDER = "squad_1@pg27.mesaschool.co"


class PaperGuardError(RuntimeError):
    """Raised when the configuration could reach anything other than the paper API."""


def normalise_base_url(url: str) -> str:
    u = (url or "").strip().lower().rstrip("/")
    if u.endswith("/v2"):
        u = u[: -len("/v2")]
    return u.rstrip("/")


def assert_paper(base_url: str, paper_flag: bool = True) -> None:
    """Startup guard for rule 1. Call before any broker network call."""
    if not paper_flag:
        raise PaperGuardError("Refusing to start: broker client is not in paper mode.")
    if normalise_base_url(base_url) != PAPER_BASE_URL:
        raise PaperGuardError(
            f"Refusing to start: ALPACA_BASE_URL must be {PAPER_BASE_URL} (paper trading only)."
        )


def to_sqlalchemy_url(url: str) -> str:
    """Hosted Postgres gives postgres:// or postgresql:// URLs; we use the psycopg 3 driver."""
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


_COMMON = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


class WebSettings(BaseSettings):
    model_config = _COMMON

    environment: str = "development"
    log_level: str = "INFO"
    database_url_readonly: SecretStr

    @property
    def sqlalchemy_url(self) -> str:
        return to_sqlalchemy_url(self.database_url_readonly.get_secret_value())


class IngestSettings(BaseSettings):
    """What news ingestion (M1) needs. Alpaca keys are optional: without them the Alpaca
    news source and the tradability check are skipped, never guessed."""

    model_config = _COMMON

    environment: str = "development"
    log_level: str = "INFO"

    alpaca_base_url: str = PAPER_BASE_URL
    alpaca_api_key_id: SecretStr | None = None
    alpaca_api_secret_key: SecretStr | None = None

    # SEC fair-access policy: requests must declare a company name and a contact email.
    edgar_contact_email: str

    database_url: SecretStr

    # Network behaviour for every external call.
    http_timeout_seconds: float = 15.0
    http_retry_attempts: int = 3

    # Ingestion filters (docs/ASSUMPTIONS.md, M1). Entry freshness (4 h) is applied later, in M2.
    ingest_max_age_hours: float = 72.0
    ingest_future_skew_minutes: float = 10.0
    min_price_usd: float = 5.0
    min_adv20_usd: float = 25_000_000.0

    @field_validator("alpaca_base_url")
    @classmethod
    def _paper_only(cls, v: str) -> str:
        assert_paper(v)  # raises PaperGuardError -> settings fail to load
        return normalise_base_url(v)

    @property
    def has_alpaca_keys(self) -> bool:
        return bool(
            self.alpaca_api_key_id
            and self.alpaca_api_secret_key
            and self.alpaca_api_key_id.get_secret_value()
            and self.alpaca_api_secret_key.get_secret_value()
        )

    @property
    def sqlalchemy_url(self) -> str:
        return to_sqlalchemy_url(self.database_url.get_secret_value())

    @property
    def edgar_user_agent(self) -> str:
        return f"Anchorline Capital paper-trading pilot {self.edgar_contact_email}"


class MailSettings(BaseSettings):
    """What the Resend checks and inbox sync need (no broker or LLM keys)."""

    model_config = _COMMON

    environment: str = "development"
    resend_api_key: SecretStr
    resend_api_base: str = "https://api.resend.com"
    mail_address: str
    database_url: SecretStr
    http_timeout_seconds: float = 15.0
    http_retry_attempts: int = 3

    @property
    def sqlalchemy_url(self) -> str:
        return to_sqlalchemy_url(self.database_url.get_secret_value())


class WorkerSettings(IngestSettings):
    """Everything the always-on worker needs. Broker keys become mandatory here."""

    alpaca_api_key_id: SecretStr
    alpaca_api_secret_key: SecretStr

    # Google Gemini. Model IDs and USD prices per million tokens (paid Standard tier) from
    # aistudio.google.com/docs/models and /docs/pricing, checked 2026-12-09. Thinking tokens
    # are billed at the output rate. gemini-3.8-flash rises to $1.50/$7.50 on 2027-01-01.
    gemini_api_key: SecretStr
    gemini_model_triage: str = "gemini-3.5-flash-lite"
    gemini_model_decision: str = "gemini-3.8-flash"
    price_triage_input_per_mtok: float = 0.30
    price_triage_output_per_mtok: float = 2.50
    price_decision_input_per_mtok: float = 0.75
    price_decision_output_per_mtok: float = 3.75
    # Hitting this stops new entries; it never stops exits (enforced from M2).
    llm_daily_budget_usd: float = 5.0

    # Resend: the system address both sends from and receives at (a domain verified in Resend).
    resend_api_key: SecretStr
    resend_api_base: str = "https://api.resend.com"
    mail_address: str
    report_recipients: Annotated[list[str], NoDecode] = Field(default_factory=list)

    dry_run: bool = True
    kill_switch: bool = False
    trading_start_date: date = date(2026, 12, 14)

    @field_validator("report_recipients", mode="before")
    @classmethod
    def _split_recipients(cls, v: object) -> object:
        if isinstance(v, str):
            return [a.strip() for a in v.split(",") if a.strip()]
        return v
