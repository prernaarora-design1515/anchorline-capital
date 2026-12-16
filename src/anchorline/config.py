"""Typed settings loaded from environment variables.

Two separate settings classes on purpose:
- WebSettings: what the Vercel dashboard may see (a read-only DB URL, nothing else).
- WorkerSettings: broker, LLM, mailbox and read/write DB secrets for the worker only.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# Rule 1. Hard-coded; no env var, policy row or email can change it.
PAPER_BASE_URL = "https://paper-api.alpaca.markets"
ALPACA_DATA_BASE_URL = "https://data.alpaca.markets"

# Only authenticated mail from this address can change pilot conditions (enforced in M6).
AUTHORISED_SENDER = "squad_1@pg27.mesaschool.co"


def is_authorised_address(addr: str) -> bool:
    """The squad address, or one of its own plus-tags (squad_1+g13@...). Google Workspace only lets the
    squad_1 account itself send as its plus-tags; DKIM/SPF are still checked separately (inbox.sender_check).
    Other squads (squad_2...) and look-alikes (squad_10@, squad_1x@) never match."""
    addr = (addr or "").strip().lower()
    local, sep, domain = addr.rpartition("@")
    want_local, _, want_domain = AUTHORISED_SENDER.rpartition("@")
    if not sep or domain != want_domain:
        return False
    return local == want_local or local.startswith(want_local + "+")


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


# env_ignore_empty: a blank `KEY=` line counts as NOT set, so a required secret cannot be satisfied by "".
_COMMON = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore", env_ignore_empty=True)


class WebSettings(BaseSettings):
    model_config = _COMMON

    environment: str = "development"
    log_level: str = "INFO"
    database_url_readonly: SecretStr
    # Family view (M8): one representative family's share of the fund. Default 14 equal shares.
    family_share_numerator: int = Field(1, ge=1)
    family_share_denominator: int = Field(14, ge=1)
    pilot_starting_equity: float = Field(100_000.0, gt=0)
    # Footer badge: empty until the form is submitted; then e.g. SUBMITTED_ON=2026-12-15 (or `anchorline mark-submitted`).
    submitted_on: str | None = None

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


class MailConfig(BaseSettings):
    """Email transport settings shared by MailSettings and WorkerSettings.

    `gmail` (default, $0): one dedicated Gmail account; SMTP to send, IMAP to read, an app password
    (needs 2-Step Verification). Sender authentication comes from the Authentication-Results header
    that Gmail's own receiving server (mx.google.com) puts on top of every received message.
    `resend`: kept from M1; needs a domain you own verified in Resend (not free if you have none).
    See docs/DECISIONS.md (2026-12-09, zero-spend).
    """

    model_config = _COMMON

    mail_transport: Literal["gmail", "resend"] = "gmail"
    mail_address: str

    gmail_app_password: SecretStr | None = None
    gmail_smtp_host: str = "smtp.gmail.com"
    gmail_smtp_port: int = 587
    gmail_imap_host: str = "imap.gmail.com"
    gmail_imap_port: int = 993
    # How far back each IMAP sync looks; older mail was already stored or is irrelevant.
    gmail_sync_days: int = 3

    resend_api_key: SecretStr | None = None
    resend_api_base: str = "https://api.resend.com"

    # Who receives reports and operator alerts. Set ONLY here (env); no email can add a recipient.
    report_recipients: Annotated[list[str], NoDecode] = Field(default_factory=list)

    @field_validator("report_recipients", mode="before")
    @classmethod
    def _split_recipients(cls, v: object) -> object:
        if isinstance(v, str):
            return [a.strip() for a in v.split(",") if a.strip()]
        return v

    @model_validator(mode="after")
    def _transport_credentials(self):
        need = {"gmail": ("gmail_app_password", self.gmail_app_password),
                "resend": ("resend_api_key", self.resend_api_key)}[self.mail_transport]
        if need[1] is None or not need[1].get_secret_value().strip():
            raise ValueError(f"{need[0].upper()} is required when MAIL_TRANSPORT={self.mail_transport}")
        return self


class MailSettings(MailConfig):
    """What the mail checks and inbox sync need (no broker or LLM keys)."""

    environment: str = "development"
    database_url: SecretStr
    http_timeout_seconds: float = 15.0
    http_retry_attempts: int = 3

    @property
    def sqlalchemy_url(self) -> str:
        return to_sqlalchemy_url(self.database_url.get_secret_value())


class SignalSettings(IngestSettings):
    """What the M2 signal funnel needs: news DB, Alpaca (prices, holdings), Gemini. No mailbox."""

    alpaca_api_key_id: SecretStr
    alpaca_api_secret_key: SecretStr

    # Google Gemini, FREE tier only (zero-spend policy, docs/DECISIONS.md 2026-12-09).
    # Model IDs from aistudio.google.com/docs/pricing + /models, checked 2026-12-09: all four are
    # stable and "Free of charge" on the free tier. Each model has its own quota, so a fallback
    # model adds capacity when the primary's quota is used up.
    gemini_api_key: SecretStr
    gemini_model_triage: str = "gemini-3.5-flash-lite"
    gemini_model_triage_fallback: str = "gemini-3.1-flash-lite"
    gemini_model_decision: str = "gemini-3.8-flash"
    gemini_model_decision_fallback: str = "gemini-3.6-flash"
    # Third decision model (2026-12-16): at the US open on 14-15 Dec both Flash models answered 503/504
    # ("overloaded") to ~95% of calls. This lighter model is already in use as the triage fallback and answered
    # normally then. Its own request caps still apply (shared with triage: the limit belongs to the model).
    gemini_model_decision_fallback2: str = "gemini-3.1-flash-lite"
    # OUR OWN request caps per model. Google publishes free-tier RPM/RPD only inside AI Studio
    # (per project), so set these at or below what AI Studio shows for your project.
    gemini_triage_rpm: int = 5
    gemini_triage_rpd: int = 200
    gemini_decision_rpm: int = 5
    gemini_decision_rpd: int = 100
    # Paid-tier USD prices per million tokens (Standard tier, 2026-12-09). Used only to log a
    # "shadow" cost so we can see what the run would cost; free-tier calls are billed $0.
    price_triage_input_per_mtok: float = 0.30
    price_triage_output_per_mtok: float = 2.50
    price_decision_input_per_mtok: float = 0.75
    price_decision_output_per_mtok: float = 3.75
    # 0 = free tier only: no paid spend is allowed, quota caps above apply. Hitting any cap stops
    # new entries; it never stops exits (exits make no LLM call).
    llm_daily_budget_usd: float = 0.0

    kill_switch: bool = False
    trading_start_date: date = date(2026, 12, 14)
    dry_run: bool = True  # M3: true = risk engine runs and records, but no order is ever sent


class WorkerSettings(SignalSettings, MailConfig):
    """Everything the always-on worker needs: signal settings plus the mailbox and order switches."""

    # M5 daily report: sent each US trading day from this US Eastern time (08:30 ET = 19:00 IST in
    # December), before the 09:30 open. Return is measured against the pilot's starting equity.
    report_time_et: str = Field("08:30", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    pilot_starting_equity: float = Field(100_000.0, gt=0)

