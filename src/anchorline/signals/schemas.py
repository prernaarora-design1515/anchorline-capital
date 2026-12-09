"""Strict output schemas for the two LLM stages (docs/M2_PLAN.md §2-3).

The JSON schema sent to Gemini is derived from these models, but Gemini ignores some keywords, so
every response is re-validated here, plus cross-field and cross-input checks the schema cannot express.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

CATALYSTS = ("earnings_beat", "guidance_raise", "deal", "acquisition_target", "insider_buying",
             "contract_win", "regulatory_approval", "other")


class TriageItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: int = Field(description="The candidate_id given in the input.")
    material: bool = Field(description="Could this move the stock noticeably within 1-3 trading days?")
    direction: Literal["up", "down", "unclear"]
    horizon_days: int | None = Field(default=None, ge=1, le=3)
    novelty: Literal["new", "repeat", "unclear"]
    confidence: float = Field(ge=0, le=1)
    reason: str = Field(min_length=3, max_length=200)


class TriageBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[TriageItem]


class DecisionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["buy", "skip"]
    ticker: str = Field(max_length=16)
    news_item_ids: list[int] = Field(min_length=1, max_length=5)
    conviction: float = Field(ge=0, le=1, description="Probability-like confidence the thesis plays out in <= 3 trading days.")
    catalyst: Literal[CATALYSTS]  # type: ignore[valid-type]
    thesis: str = Field(min_length=40, max_length=600)
    invalidation: str = Field(min_length=20, max_length=300)
    planned_holding_days: int = Field(ge=1, le=3, description="Entry day counts as day 1.")
    stop_loss_pct: float = Field(ge=1, le=10)
    take_profit_pct: float = Field(ge=1, le=25)
    priced_in: Literal["no", "partly", "fully"]
    conflicts: str | None = Field(default=None, max_length=400)
    skip_reason: str | None = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def _cross_field(self):
        if self.take_profit_pct <= self.stop_loss_pct:
            raise ValueError("take_profit_pct must exceed stop_loss_pct")
        if self.action == "skip" and not (self.skip_reason or "").strip():
            raise ValueError("skip_reason is required when action=skip")
        if self.action == "buy" and self.priced_in == "fully":
            raise ValueError("action=buy is not allowed when priced_in=fully")
        if len(set(self.news_item_ids)) != len(self.news_item_ids):
            raise ValueError("news_item_ids must be unique")
        return self


class InputMismatch(ValueError):
    """The model cited something it was not given."""


def check_against_input(d: DecisionOut, *, ticker: str, allowed_ids: set[int], had_conflicts: bool) -> None:
    if d.ticker.strip().upper() != ticker.upper():
        raise InputMismatch(f"ticker {d.ticker!r} is not the candidate {ticker!r}")
    unknown = sorted(set(d.news_item_ids) - allowed_ids)
    if unknown:
        raise InputMismatch(f"news_item_ids not in the input: {unknown}")
    if had_conflicts and not (d.conflicts or "").strip():
        raise InputMismatch("conflicting items were supplied but `conflicts` is empty")


def check_triage_against_input(b: TriageBatch, allowed: set[int]) -> None:
    ids = [i.candidate_id for i in b.items]
    unknown = sorted(set(ids) - allowed)
    if unknown:
        raise InputMismatch(f"candidate_id not in the input: {unknown}")
    if len(set(ids)) != len(ids):
        raise InputMismatch("duplicate candidate_id in triage output")


def gemini_schema(model: type[BaseModel]) -> dict:
    """JSON schema for `response_json_schema`, with titles stripped (noise for the model)."""

    def strip(x):
        if isinstance(x, dict):
            return {k: strip(v) for k, v in x.items() if k != "title"}
        if isinstance(x, list):
            return [strip(v) for v in x]
        return x

    return strip(model.model_json_schema())
