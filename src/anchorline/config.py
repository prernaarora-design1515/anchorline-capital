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


class WorkerSettings(BaseSettings):
    model_config = _COMMON

    environment: str = "development"
    log_level: str = "INFO"

    alpaca_base_url: str = PAPER_BASE_URL
    alpaca_api_key_id: SecretStr
    alpaca_api_secret_key: SecretStr

    anthropic_api_key: SecretStr
    # Model IDs and USD prices per million tokens, from platform.claude.com pricing and models
    # pages (checked 2026-12-09). Haiku price is the <=100K-token-prompt tier ($0.50/$2.50 above).
    anthropic_model_triage: str = "claude-haiku-5-5"
    anthropic_model_decision: str = "claude-sonnet-5-5"
    price_triage_input_per_mtok: float = 0.10
    price_triage_output_per_mtok: float = 0.50
    price_decision_input_per_mtok: float = 2.00
    price_decision_output_per_mtok: float = 10.00

    mail_address: str
    mail_app_password: SecretStr
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    imap_host: str = "imap.gmail.com"
    imap_port: int = 993
    report_recipients: Annotated[list[str], NoDecode] = Field(default_factory=list)

    edgar_contact_email: str = ""

    database_url: SecretStr

    dry_run: bool = True
    kill_switch: bool = False
    trading_start_date: date = date(2026, 12, 14)

    # Network behaviour for every external call.
    http_timeout_seconds: float = 15.0
    http_retry_attempts: int = 3

    @field_validator("report_recipients", mode="before")
    @classmethod
    def _split_recipients(cls, v: object) -> object:
        if isinstance(v, str):
            return [a.strip() for a in v.split(",") if a.strip()]
        return v

    @field_validator("alpaca_base_url")
    @classmethod
    def _paper_only(cls, v: str) -> str:
        assert_paper(v)  # raises PaperGuardError -> settings fail to load
        return normalise_base_url(v)

    @property
    def sqlalchemy_url(self) -> str:
        return to_sqlalchemy_url(self.database_url.get_secret_value())

    @property
    def edgar_user_agent(self) -> str:
        # SEC fair-access policy: declare a company name and an admin contact email.
        contact = self.edgar_contact_email or self.mail_address
        return f"Anchorline Capital paper-trading pilot {contact}"
