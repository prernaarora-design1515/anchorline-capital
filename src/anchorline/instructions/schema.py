"""What the model may propose. Fields outside this list (final day, stop-loss bounds, live trading,
recipients, keys) simply do not exist here, so the model cannot ask for them."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

NumberField = Literal[
    "target_position_pct", "hard_cap_pct", "trim_trigger_pct", "cash_floor_pct", "max_holding_sessions",
    "max_open_positions", "max_new_buys_per_day", "max_sector_pct", "risk_per_trade_pct", "min_price_usd",
    "min_adv20_usd", "min_score", "daily_loss_stop_pct", "drawdown_stop_pct",
]
ListField = Literal[
    "banned_tickers", "allowed_tickers", "banned_sectors", "allowed_sectors", "banned_sources",
    "report_sections", "standing_instructions",
]
FieldName = Literal[
    "target_position_pct", "hard_cap_pct", "trim_trigger_pct", "cash_floor_pct", "max_holding_sessions",
    "max_open_positions", "max_new_buys_per_day", "max_sector_pct", "risk_per_trade_pct", "min_price_usd",
    "min_adv20_usd", "min_score", "daily_loss_stop_pct", "drawdown_stop_pct",
    "entries_enabled",
    "banned_tickers", "allowed_tickers", "banned_sectors", "allowed_sectors", "banned_sources",
    "report_sections", "standing_instructions",
    "report_time_et", "source_trust_cap",
]
NUMBER_FIELDS = set(NumberField.__args__)
LIST_FIELDS = set(ListField.__args__)
INT_FIELDS = {"max_holding_sessions", "max_open_positions", "max_new_buys_per_day"}


class FieldChange(BaseModel):
    field: FieldName
    op: Literal["set", "multiply", "add", "remove"]
    number: float | None = None  # numeric value, multiplier (0.5 = halve) or increment
    flag: bool | None = None  # entries_enabled
    items: list[str] = Field(default_factory=list, max_length=50)  # tickers, sectors, source keys, sections
    text: str | None = Field(None, max_length=500)  # report time "HH:MM", or a standing instruction
    quote: str = Field(..., max_length=400)  # the exact words in fresh_text this change comes from


class Action(BaseModel):
    kind: Literal["sell_ticker", "sell_all"]
    ticker: str | None = Field(None, max_length=10)
    quote: str = Field(..., max_length=400)


class InstructionOut(BaseModel):
    classification: Literal["condition_change", "question_or_information", "irrelevant"]
    changes: list[FieldChange] = Field(default_factory=list, max_length=20)
    actions: list[Action] = Field(default_factory=list, max_length=20)
    keep_existing_positions: bool = False  # the email says a new ban should not force sales
    effective_at_utc: str | None = None  # only if the email names a FUTURE start time
    forbidden_requests: list[str] = Field(default_factory=list, max_length=10)
    unclear: list[str] = Field(default_factory=list, max_length=10)
