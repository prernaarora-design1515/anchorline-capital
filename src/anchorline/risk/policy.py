"""Risk limits, versioned in `policy_versions` so an authenticated email (M6) can change them.

Every field has HARD bounds in code. A policy row (from any origin) that breaks a bound is refused,
so no email can raise a position above the pilot's 10% rule, remove the cash floor, allow shorting,
or stretch holding past 3 trading days. Values are strategy choices within those bounds; the
reasoning for each default is in docs/M3_RISK.md.
"""

from __future__ import annotations

from datetime import date, time
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from anchorline.db.models import PolicyVersion
from anchorline.timeutil import utcnow


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    # --- pilot rules (bounds = the rule itself) ---
    target_position_pct: float = Field(8.0, gt=0, le=8.0)  # rule 4: size new positions at <= 8%
    hard_cap_pct: float = Field(10.0, gt=0, le=10.0)  # rule 4: never above 10%
    trim_trigger_pct: float = Field(9.5, gt=0, le=9.5)  # rule 4: trim if drift passes 9.5%
    cash_floor_pct: float = Field(10.0, ge=10.0, le=90.0)  # rule 5: keep >= 10% cash
    max_holding_sessions: int = Field(3, ge=1, le=3)  # rule 3: entry day = day 1
    # --- strategy limits (bounded so they cannot be set to something reckless) ---
    max_open_positions: int = Field(8, ge=0, le=11)
    max_new_buys_per_day: int = Field(6, ge=0, le=12)
    max_sector_pct: float = Field(25.0, gt=0, le=40.0)
    risk_per_trade_pct: float = Field(0.75, gt=0, le=1.5)  # equity lost if the stop is hit
    min_price_usd: float = Field(5.0, ge=1.0)
    min_adv20_usd: float = Field(25_000_000, ge=1_000_000)
    max_spread_bps: float = Field(50.0, gt=0, le=100.0)
    max_quote_age_s: float = Field(60.0, gt=0, le=300.0)
    max_chase_pct: float = Field(1.5, ge=0, le=5.0)  # ask may be at most this % above the decision's reference
    max_proposal_age_min: float = Field(30.0, gt=0, le=240.0)
    min_score: float = Field(0.55, ge=0.4, le=1.0)
    daily_loss_stop_pct: float = Field(2.0, gt=0, le=5.0)  # vs previous close equity
    drawdown_stop_pct: float = Field(6.0, gt=0, le=15.0)  # vs peak equity since the start
    stop_loss_pct_min: float = Field(1.0, ge=0.5)
    stop_loss_pct_max: float = Field(10.0, le=15.0)
    limit_offset_bps: float = Field(20.0, ge=0, le=100.0)  # marketable limit = ask * (1 + offset)
    entry_ttl_min: float = Field(5.0, gt=0, le=30.0)  # cancel an entry still unfilled after this
    exit_ttl_min: float = Field(3.0, gt=0, le=15.0)  # re-price an exit still unfilled after this
    time_exit_start_et: time = time(15, 0)  # on the deadline session, start selling here
    final_day: date = date(2026, 12, 18)  # rule 9
    final_day_entry_cutoff_et: time = time(12, 0)  # Q1 default
    final_day_flatten_et: time = time(15, 30)
    close_unexplained_positions: bool = True  # Q2 default: close at next safe moment + alert
    entries_enabled: bool = True

    @model_validator(mode="after")
    def _consistent(self) -> "Policy":
        if not self.target_position_pct < self.trim_trigger_pct < self.hard_cap_pct:
            raise ValueError("need target_position_pct < trim_trigger_pct < hard_cap_pct")
        if self.stop_loss_pct_min >= self.stop_loss_pct_max:
            raise ValueError("stop_loss_pct_min must be below stop_loss_pct_max")
        if self.time_exit_start_et >= time(15, 55) or self.final_day_flatten_et >= time(15, 50):
            raise ValueError("exits must start well before the 16:00 ET close")
        return self


DEFAULT = Policy()


def as_params(p: Policy) -> dict[str, Any]:
    return p.model_dump(mode="json")


def current(s: Session, *, now=None) -> tuple[Policy, int]:
    """The newest policy in force (seeding version 1 with the defaults if the table is empty)."""
    now = now or utcnow()
    row = s.scalars(select(PolicyVersion).where(PolicyVersion.effective_from <= now)
                    .order_by(PolicyVersion.version.desc()).limit(1)).first()
    if row is None:
        row = s.scalars(select(PolicyVersion).order_by(PolicyVersion.version.desc()).limit(1)).first()
    if row is None:
        row = PolicyVersion(version=1, origin="default", params=as_params(DEFAULT), effective_from=now,
                            note="M3 defaults (docs/M3_RISK.md)")
        s.add(row)
        s.commit()
    return Policy.model_validate(row.params), row.id


def propose_change(s: Session, changes: dict[str, Any], *, origin: str, note: str | None = None,
                   email_in_id: int | None = None, now=None) -> PolicyVersion:
    """Validate and store a new version. Raises ValueError (pydantic) if any bound is broken."""
    base, _ = current(s, now=now)
    new = Policy.model_validate({**as_params(base), **changes})
    old_p, new_p = as_params(base), as_params(new)
    diff = {k: [old_p[k], new_p[k]] for k in new_p if old_p[k] != new_p[k]}
    last = s.scalars(select(PolicyVersion).order_by(PolicyVersion.version.desc()).limit(1)).first()
    row = PolicyVersion(version=(last.version if last else 0) + 1, origin=origin, params=new_p, diff=diff,
                        note=note, email_in_id=email_in_id, effective_from=now or utcnow())
    s.add(row)
    s.commit()
    return row
