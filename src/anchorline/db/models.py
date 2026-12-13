"""Database schema. All timestamps are UTC (timestamptz)."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

JsonType = JSON().with_variant(JSONB(), "postgresql")
Money = Numeric(18, 6)
# BigInteger primary keys, but plain INTEGER on SQLite so autoincrement works in tests.
PK = BigInteger().with_variant(Integer(), "sqlite")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    type_annotation_map = {datetime: DateTime(timezone=True), dict[str, Any]: JsonType}


class Source(Base):
    """A news/filing source and its trust score (learning in M7)."""

    __tablename__ = "sources"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(32))  # news_api | filing | press_wire | macro
    base_url: Mapped[str | None] = mapped_column(Text)
    trust_prior: Mapped[Decimal] = mapped_column(Numeric(6, 4))
    trust_score: Mapped[Decimal] = mapped_column(Numeric(6, 4))
    trust_reason: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_ok_at: Mapped[datetime | None]
    last_error_at: Mapped[datetime | None]
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    # M1 health fields
    last_attempt_at: Mapped[datetime | None]
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    last_items_new: Mapped[int | None] = mapped_column(Integer)


class NewsItem(Base):
    __tablename__ = "news_items"
    __table_args__ = (
        UniqueConstraint("source_id", "url", name="uq_news_source_url"),
        UniqueConstraint("source_id", "external_id", name="uq_news_source_external_id"),
    )
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"))
    external_id: Mapped[str | None] = mapped_column(String(200))
    url: Mapped[str] = mapped_column(Text)
    headline: Mapped[str] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text)
    body: Mapped[str | None] = mapped_column(Text)
    tickers: Mapped[dict[str, Any]] = mapped_column(default=dict)  # {"symbols": [...]}
    event_type: Mapped[str | None] = mapped_column(String(64))
    # NULL only on rejected rows (no verifiable publish time); accepted rows always have it.
    published_at: Mapped[datetime | None]
    fetched_at: Mapped[datetime] = mapped_column(default=utcnow)
    # Same story across sources shares a dedup_group; every URL is kept as its own row.
    dedup_group: Mapped[str | None] = mapped_column(String(64), index=True)
    raw: Mapped[dict[str, Any] | None]
    # M1 additions
    canonical_url: Mapped[str | None] = mapped_column(Text, index=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    scope: Mapped[str] = mapped_column(String(16), default="company")  # company | macro
    status: Mapped[str] = mapped_column(String(16), default="accepted", index=True)  # accepted | rejected
    reject_reason: Mapped[str | None] = mapped_column(String(64))
    published_at_raw: Mapped[str | None] = mapped_column(String(64))
    meta: Mapped[dict[str, Any] | None]


class NewsItemTicker(Base):
    """Tickers a news item refers to, with the eligibility verdict at ingest time."""

    __tablename__ = "news_item_tickers"
    __table_args__ = (UniqueConstraint("news_item_id", "symbol", name="uq_news_item_ticker"),)
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    news_item_id: Mapped[int] = mapped_column(ForeignKey("news_items.id"), index=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    cik: Mapped[str | None] = mapped_column(String(10))
    eligible: Mapped[bool | None] = mapped_column(Boolean)  # None = not verified (no Alpaca keys)
    ineligible_reason: Mapped[str | None] = mapped_column(String(64))


class Instrument(Base):
    """Daily cache of tradability and liquidity per symbol."""

    __tablename__ = "instruments"
    __table_args__ = (UniqueConstraint("symbol", "as_of", name="uq_instrument_symbol_day"),)
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    as_of: Mapped[date] = mapped_column(Date)
    cik: Mapped[str | None] = mapped_column(String(10))
    name: Mapped[str | None] = mapped_column(Text)
    exchange: Mapped[str | None] = mapped_column(String(16))
    asset_class: Mapped[str | None] = mapped_column(String(16))
    status: Mapped[str | None] = mapped_column(String(16))
    alpaca_tradable: Mapped[bool | None] = mapped_column(Boolean)
    last_close: Mapped[Decimal | None] = mapped_column(Money)
    adv20_usd: Mapped[Decimal | None] = mapped_column(Numeric(20, 2))
    eligible: Mapped[bool | None] = mapped_column(Boolean)
    reason: Mapped[str | None] = mapped_column(String(64))
    checked_at: Mapped[datetime] = mapped_column(default=utcnow)
    sector: Mapped[str | None] = mapped_column(String(48))  # M3: broad SIC division from SEC submissions


class SourceFetchRun(Base):
    """One row per fetch of one source: the health history."""

    __tablename__ = "source_fetch_runs"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"), index=True)
    started_at: Mapped[datetime] = mapped_column(default=utcnow)
    finished_at: Mapped[datetime | None]
    ok: Mapped[bool] = mapped_column(Boolean, default=False)
    skipped: Mapped[bool] = mapped_column(Boolean, default=False)
    items_seen: Mapped[int] = mapped_column(Integer, default=0)
    items_new: Mapped[int] = mapped_column(Integer, default=0)
    items_dup: Mapped[int] = mapped_column(Integer, default=0)
    items_rejected: Mapped[int] = mapped_column(Integer, default=0)
    items_malformed: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)


class PolicyVersion(Base):
    """Versioned pilot limits. Email condition changes (M6) append a new version."""

    __tablename__ = "policy_versions"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    version: Mapped[int] = mapped_column(Integer, unique=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    effective_from: Mapped[datetime] = mapped_column(default=utcnow)
    origin: Mapped[str] = mapped_column(String(32))  # default | email | operator
    email_in_id: Mapped[int | None] = mapped_column(ForeignKey("emails_in.id"))
    params: Mapped[dict[str, Any]]
    diff: Mapped[dict[str, Any] | None]
    note: Mapped[str | None] = mapped_column(Text)


class SignalRun(Base):
    """One pass of the M2 funnel: counts per stage, LLM calls, errors."""

    __tablename__ = "signal_runs"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    finished_at: Mapped[datetime | None]
    mode: Mapped[str] = mapped_column(String(8), default="live")  # live | replay
    ok: Mapped[bool] = mapped_column(Boolean, default=False)
    counts: Mapped[dict[str, Any] | None]
    error: Mapped[str | None] = mapped_column(Text)


class Decision(Base):
    """Every proposal, including skips and risk rejections, with its reason.

    Exactly one row per (ticker, story group, mode): a restart or re-poll never re-decides a story.
    """

    __tablename__ = "decisions"
    __table_args__ = (UniqueConstraint("ticker", "dedup_group", "mode", name="uq_decision_candidate"),)
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    ticker: Mapped[str | None] = mapped_column(String(16), index=True)
    stage: Mapped[str] = mapped_column(String(16))  # rules | triage | decision | risk
    action: Mapped[str] = mapped_column(String(8))  # buy | skip
    status: Mapped[str] = mapped_column(String(16))  # proposed | approved | resized | rejected | skipped
    reason: Mapped[str | None] = mapped_column(Text)
    conviction: Mapped[Decimal | None] = mapped_column(Numeric(6, 4))
    score: Mapped[Decimal | None] = mapped_column(Numeric(6, 4))
    thesis: Mapped[str | None] = mapped_column(Text)
    invalidation: Mapped[str | None] = mapped_column(Text)
    planned_holding_days: Mapped[int | None] = mapped_column(Integer)
    planned_exit_date: Mapped[date | None] = mapped_column(Date)
    stop_price: Mapped[Decimal | None] = mapped_column(Money)
    take_profit_price: Mapped[Decimal | None] = mapped_column(Money)
    news_item_ids: Mapped[dict[str, Any]] = mapped_column(default=dict)  # {"ids": [...]}
    policy_version_id: Mapped[int | None] = mapped_column(ForeignKey("policy_versions.id"))
    payload: Mapped[dict[str, Any] | None]
    # M2 (migration 0003)
    mode: Mapped[str] = mapped_column(String(8), default="live")  # live | replay (replay never trades)
    dedup_group: Mapped[str | None] = mapped_column(String(64), index=True)
    stage_detail: Mapped[dict[str, Any] | None]  # triage output
    market_context: Mapped[dict[str, Any] | None]
    components: Mapped[dict[str, Any] | None]  # every score factor + threshold
    reference_price: Mapped[Decimal | None] = mapped_column(Money)
    stop_loss_pct: Mapped[Decimal | None] = mapped_column(Numeric(8, 4))
    take_profit_pct: Mapped[Decimal | None] = mapped_column(Numeric(8, 4))
    catalyst: Mapped[str | None] = mapped_column(String(32))
    priced_in: Mapped[str | None] = mapped_column(String(8))
    conflicts: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(String(64))
    prompt_version: Mapped[str | None] = mapped_column(String(16))
    llm_raw: Mapped[str | None] = mapped_column(Text)
    validation_error: Mapped[str | None] = mapped_column(Text)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("signal_runs.id"))
    # M3 (migration 0004): every risk check with its numbers, and when the risk engine ruled.
    risk: Mapped[dict[str, Any] | None]
    risk_at: Mapped[datetime | None]


class Trade(Base):
    """One round trip. Carries a frozen copy of its reason (rule 8)."""

    __tablename__ = "trades"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    decision_id: Mapped[int] = mapped_column(ForeignKey("decisions.id"))
    ticker: Mapped[str] = mapped_column(String(16), index=True)
    status: Mapped[str] = mapped_column(String(16))  # pending | open | closing | closed | cancelled
    # Rule 8 snapshot
    headline: Mapped[str] = mapped_column(Text)
    source_name: Mapped[str] = mapped_column(String(200))
    news_url: Mapped[str] = mapped_column(Text)
    news_published_at: Mapped[datetime]
    thesis: Mapped[str] = mapped_column(Text)
    planned_exit_date: Mapped[date] = mapped_column(Date)
    # Rule 3: last session (entry session counts as day 1) by which the position must be sold
    entry_session_date: Mapped[date | None] = mapped_column(Date)
    exit_deadline_session: Mapped[date | None] = mapped_column(Date)
    entry_qty: Mapped[Decimal | None] = mapped_column(Money)
    entry_avg_price: Mapped[Decimal | None] = mapped_column(Money)
    entered_at: Mapped[datetime | None]
    exit_qty: Mapped[Decimal | None] = mapped_column(Money)
    exit_avg_price: Mapped[Decimal | None] = mapped_column(Money)
    exited_at: Mapped[datetime | None]
    exit_reason: Mapped[str | None] = mapped_column(String(32))  # stop | target | time | policy | final
    realized_pnl: Mapped[Decimal | None] = mapped_column(Money)
    return_pct: Mapped[Decimal | None] = mapped_column(Numeric(10, 6))
    spy_return_pct: Mapped[Decimal | None] = mapped_column(Numeric(10, 6))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    # M3 (migration 0004)
    stop_price: Mapped[Decimal | None] = mapped_column(Money)
    take_profit_price: Mapped[Decimal | None] = mapped_column(Money)
    policy_version_id: Mapped[int | None] = mapped_column(ForeignKey("policy_versions.id"))
    exit_attempts: Mapped[int] = mapped_column(Integer, default=0)
    protect_attempts: Mapped[int] = mapped_column(Integer, default=0)
    current_qty: Mapped[Decimal | None] = mapped_column(Money)
    dry_run: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime | None]


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    client_order_id: Mapped[str] = mapped_column(String(128), unique=True)  # deterministic
    broker_order_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    trade_id: Mapped[int | None] = mapped_column(ForeignKey("trades.id"))
    decision_id: Mapped[int | None] = mapped_column(ForeignKey("decisions.id"))
    ticker: Mapped[str] = mapped_column(String(16))
    side: Mapped[str] = mapped_column(String(8))  # buy | sell
    order_type: Mapped[str] = mapped_column(String(16))
    time_in_force: Mapped[str] = mapped_column(String(8))
    order_class: Mapped[str | None] = mapped_column(String(16))
    qty: Mapped[Decimal] = mapped_column(Money)
    limit_price: Mapped[Decimal | None] = mapped_column(Money)
    stop_price: Mapped[Decimal | None] = mapped_column(Money)
    status: Mapped[str] = mapped_column(String(32))
    filled_qty: Mapped[Decimal | None] = mapped_column(Money)
    filled_avg_price: Mapped[Decimal | None] = mapped_column(Money)
    submitted_at: Mapped[datetime | None]
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
    raw: Mapped[dict[str, Any] | None]
    purpose: Mapped[str | None] = mapped_column(String(16))  # entry | protect | exit | trim
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"))  # bracket legs
    error: Mapped[str | None] = mapped_column(Text)


class TrustUpdate(Base):
    """M7: how one closed trade changed one supporting source's trust (before, after, evidence)."""

    __tablename__ = "trust_updates"
    __table_args__ = (UniqueConstraint("source_id", "trade_id", name="uq_trust_source_trade"),)
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"))
    trade_id: Mapped[int] = mapped_column(ForeignKey("trades.id"))
    trust_before: Mapped[Decimal] = mapped_column(Numeric(6, 4))
    trust_after: Mapped[Decimal] = mapped_column(Numeric(6, 4))
    trade_return: Mapped[Decimal | None] = mapped_column(Numeric(10, 6))
    spy_return: Mapped[Decimal | None] = mapped_column(Numeric(10, 6))
    excess_return: Mapped[Decimal | None] = mapped_column(Numeric(10, 6))
    outcome: Mapped[Decimal] = mapped_column(Numeric(6, 4))
    weight: Mapped[Decimal] = mapped_column(Numeric(6, 4))
    event_type: Mapped[str | None] = mapped_column(String(64))
    method: Mapped[str] = mapped_column(String(32))
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class PilotAction(Base):
    """A one-off order from authenticated email: sell one name, or everything. Applies to trades opened
    before it was created; the executor sells them through its normal exit path (idempotent)."""

    __tablename__ = "pilot_actions"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))  # sell_ticker | sell_all
    ticker: Mapped[str | None] = mapped_column(String(16))
    email_in_id: Mapped[int | None] = mapped_column(ForeignKey("emails_in.id"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    note: Mapped[str | None] = mapped_column(Text)


class Alert(Base):
    """Something a human should know about (shown in the report and dashboard). Never blocks exits."""

    __tablename__ = "alerts"
    __table_args__ = (UniqueConstraint("dedup_key", name="uq_alert_dedup"),)
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    dedup_key: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(48))
    severity: Mapped[str] = mapped_column(String(8), default="warn")  # info | warn | critical
    ticker: Mapped[str | None] = mapped_column(String(16))
    message: Mapped[str] = mapped_column(Text)
    details: Mapped[dict[str, Any] | None]


class Lease(Base):
    """A named lock with an expiry, so two worker processes never trade at the same time."""

    __tablename__ = "leases"
    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    holder: Mapped[str] = mapped_column(String(128))
    expires_at: Mapped[datetime]


class PortfolioSnapshot(Base):
    __tablename__ = "portfolio_snapshots"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    taken_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    kind: Mapped[str] = mapped_column(String(16))  # intraday | close
    equity: Mapped[Decimal] = mapped_column(Money)
    cash: Mapped[Decimal] = mapped_column(Money)
    long_market_value: Mapped[Decimal | None] = mapped_column(Money)
    spy_price: Mapped[Decimal | None] = mapped_column(Money)
    positions: Mapped[dict[str, Any]] = mapped_column(default=dict)


class EmailIn(Base):
    __tablename__ = "emails_in"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    message_id: Mapped[str] = mapped_column(String(512), unique=True)  # exactly-once key
    received_at: Mapped[datetime | None]
    fetched_at: Mapped[datetime] = mapped_column(default=utcnow)
    from_addr: Mapped[str | None] = mapped_column(String(320))
    subject: Mapped[str | None] = mapped_column(Text)
    auth_results: Mapped[str | None] = mapped_column(Text)
    authenticated: Mapped[bool] = mapped_column(Boolean, default=False)
    classification: Mapped[str | None] = mapped_column(String(32))
    body_text: Mapped[str | None] = mapped_column(Text)
    processed_at: Mapped[datetime | None]
    outcome: Mapped[str | None] = mapped_column(Text)


class EmailOut(Base):
    __tablename__ = "emails_out"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    dedup_key: Mapped[str] = mapped_column(String(128), unique=True)  # e.g. report:2026-12-14
    kind: Mapped[str] = mapped_column(String(32))  # report | reply | alert | doctor
    to_addrs: Mapped[dict[str, Any]]
    subject: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    in_reply_to: Mapped[str | None] = mapped_column(String(512))
    status: Mapped[str] = mapped_column(String(16))  # pending | sent | failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    sent_at: Mapped[datetime | None]


class Report(Base):
    """One daily report (or the final wrap-up): the facts are frozen here, so a retry sends the same email."""

    __tablename__ = "reports"
    __table_args__ = (UniqueConstraint("report_key", name="uq_report_key"),)
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    report_key: Mapped[str] = mapped_column(String(64))  # report:2026-12-14 | wrapup:2026-12-18
    kind: Mapped[str] = mapped_column(String(16))  # daily | wrapup
    report_date: Mapped[date]
    window_start: Mapped[datetime]
    window_end: Mapped[datetime] = mapped_column(index=True)
    facts: Mapped[dict[str, Any]]
    summary: Mapped[str | None] = mapped_column(Text)
    summary_source: Mapped[str] = mapped_column(String(16))  # llm | template
    email_out_id: Mapped[int | None] = mapped_column(PK, ForeignKey("emails_out.id"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class LlmUsage(Base):
    __tablename__ = "llm_usage"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    purpose: Mapped[str] = mapped_column(String(32))  # triage | decision | email | report
    model: Mapped[str] = mapped_column(String(64))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), default=0)
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    error: Mapped[str | None] = mapped_column(Text)
    decision_id: Mapped[int | None] = mapped_column(ForeignKey("decisions.id"))
    # M2 (migration 0003). output_tokens excludes thinking; cost counts both (thinking billed as output).
    thoughts_tokens: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    prompt_version: Mapped[str | None] = mapped_column(String(16))
    price_in_per_mtok: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    price_out_per_mtok: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    request_hash: Mapped[str | None] = mapped_column(String(64))
    run_id: Mapped[int | None] = mapped_column(ForeignKey("signal_runs.id"))


class JobRun(Base):
    __tablename__ = "job_runs"
    __table_args__ = (UniqueConstraint("job_name", "run_key", name="uq_job_run_key"),)
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    job_name: Mapped[str] = mapped_column(String(64))
    run_key: Mapped[str] = mapped_column(String(128))  # e.g. session date, makes jobs idempotent
    started_at: Mapped[datetime] = mapped_column(default=utcnow)
    finished_at: Mapped[datetime | None]
    status: Mapped[str] = mapped_column(String(16))  # running | ok | error | skipped
    error: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict[str, Any] | None]


class Heartbeat(Base):
    """Latest liveness signal per component; shown on the dashboard /health page."""

    __tablename__ = "heartbeats"
    component: Mapped[str] = mapped_column(String(32), primary_key=True)
    last_beat_at: Mapped[datetime]
    details: Mapped[dict[str, Any] | None]


class Tick(Base):
    """One scheduler tick by any runner (GitHub Actions, the PC): when, who, whether it held the lease.

    Used for the staleness alert (dashboard + daily report) and to measure how regular the schedule is.
    """

    __tablename__ = "ticks"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(index=True)
    finished_at: Mapped[datetime | None]
    runner: Mapped[str] = mapped_column(String(64))
    holder: Mapped[str] = mapped_column(String(128))
    phase: Mapped[str | None] = mapped_column(String(32))
    standby: Mapped[bool] = mapped_column(Boolean, default=False)
    ran: Mapped[dict[str, Any] | None]
    error: Mapped[str | None] = mapped_column(String(500))
