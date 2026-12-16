"""Risk limits, versioned in `policy_versions` so an authenticated email (M6) can change them.

Every field has HARD bounds in code. A policy row (from any origin) that breaks a bound is refused,
so no email can raise a position above the pilot's 10% rule, remove the cash floor, allow shorting,
or stretch holding past 3 trading days. Values are strategy choices within those bounds; the
reasoning for each default is in docs/M3_RISK.md.
"""

from __future__ import annotations

from datetime import date, time
from typing import Any

import re

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from anchorline.db.models import PolicyVersion
from anchorline.risk.sectors import SECTOR_NAMES
from anchorline.timeutil import utcnow

TICKER_RE = re.compile(r"^[A-Z]{1,5}([.-][A-Z])?$")
REPORT_SECTIONS = ("track_record", "open_positions", "source_trust", "policy", "cost")  # optional; the rest always
SOURCE_KEYS = ("sec_8k", "sec_form4", "alpaca_benzinga", "fed_press", "bls_releases", "bea_releases")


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
    max_trade_age_s: float = Field(120.0, gt=0, le=300.0)  # last IEX trade used when only the IEX spread is wide
    price_from_last_trade_when_wide: bool = True  # see risk.engine.price_anchor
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
    # --- set by authenticated email (M6); empty = no restriction ---
    banned_tickers: tuple[str, ...] = ()
    allowed_tickers: tuple[str, ...] = ()  # non-empty = buy only these
    banned_sectors: tuple[str, ...] = ()
    allowed_sectors: tuple[str, ...] = ()  # non-empty = buy only in these
    ban_exempt_tickers: tuple[str, ...] = ()  # held names the squad said to keep despite a new ban
    banned_sources: tuple[str, ...] = ()  # source keys whose items never support a trade
    source_trust_caps: dict[str, float] = Field(default_factory=dict)  # source key -> max trust used
    report_time_et: time | None = None  # None = REPORT_TIME_ET setting
    report_sections: tuple[str, ...] = ()  # optional sections to include; empty = all
    standing_instructions: tuple[str, ...] = ()  # free text from the squad, passed to the decision model

    @field_validator("banned_tickers", "allowed_tickers", "ban_exempt_tickers", mode="before")
    @classmethod
    def _tickers(cls, v):
        out = tuple(dict.fromkeys(str(x).strip().upper().lstrip("$") for x in (v or ())))
        bad = [x for x in out if not TICKER_RE.match(x)]
        if bad:
            raise ValueError(f"not a valid ticker: {bad}")
        if len(out) > 200:
            raise ValueError("at most 200 tickers")
        return out

    @field_validator("banned_sectors", "allowed_sectors", mode="before")
    @classmethod
    def _sectors(cls, v):
        names = {n.lower(): n for n in SECTOR_NAMES}
        out = []
        for x in v or ():
            n = names.get(str(x).strip().lower())
            if n is None:
                raise ValueError(f"unknown sector {x!r}; known: {', '.join(SECTOR_NAMES)}")
            out.append(n)
        return tuple(dict.fromkeys(out))

    @field_validator("banned_sources", mode="before")
    @classmethod
    def _sources(cls, v):
        out = tuple(dict.fromkeys(str(x).strip().lower() for x in (v or ())))
        bad = [x for x in out if x not in SOURCE_KEYS]
        if bad:
            raise ValueError(f"unknown source {bad}; known: {', '.join(SOURCE_KEYS)}")
        return out

    @field_validator("source_trust_caps", mode="before")
    @classmethod
    def _caps(cls, v):
        out = {}
        for k, x in dict(v or {}).items():
            k = str(k).strip().lower()
            if k not in SOURCE_KEYS:
                raise ValueError(f"unknown source {k!r}")
            x = float(x)
            if not 0.0 <= x <= 1.0:
                raise ValueError("trust caps must be between 0 and 1")
            out[k] = x
        return out

    @field_validator("report_sections", mode="before")
    @classmethod
    def _sections(cls, v):
        out = tuple(dict.fromkeys(str(x).strip().lower() for x in (v or ())))
        bad = [x for x in out if x not in REPORT_SECTIONS]
        if bad:
            raise ValueError(f"unknown report section {bad}; optional sections: {', '.join(REPORT_SECTIONS)}")
        return out

    @field_validator("standing_instructions", mode="before")
    @classmethod
    def _instructions(cls, v):
        out = tuple(" ".join(str(x).split())[:500] for x in (v or ()) if str(x).strip())
        if len(out) > 10:
            raise ValueError("at most 10 standing instructions")
        return out

    @model_validator(mode="after")
    def _consistent(self) -> "Policy":
        if not self.target_position_pct < self.trim_trigger_pct < self.hard_cap_pct:
            raise ValueError("need target_position_pct < trim_trigger_pct < hard_cap_pct")
        if self.stop_loss_pct_min >= self.stop_loss_pct_max:
            raise ValueError("stop_loss_pct_min must be below stop_loss_pct_max")
        if self.report_time_et is not None and not time(6, 0) <= self.report_time_et <= time(9, 0):
            raise ValueError("report time must be between 06:00 and 09:00 ET (before the 09:30 open)")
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
                   email_in_id: int | None = None, now=None, commit: bool = True) -> PolicyVersion:
    """Validate and store a new version. Raises ValueError (pydantic) if any bound is broken."""
    base, _ = current(s, now=now)
    new = Policy.model_validate({**as_params(base), **changes})
    old_p, new_p = as_params(base), as_params(new)
    diff = {k: [old_p[k], new_p[k]] for k in new_p if old_p[k] != new_p[k]}
    last = s.scalars(select(PolicyVersion).order_by(PolicyVersion.version.desc()).limit(1)).first()
    row = PolicyVersion(version=(last.version if last else 0) + 1, origin=origin, params=new_p, diff=diff,
                        note=note, email_in_id=email_in_id, effective_from=now or utcnow())
    s.add(row)
    if commit:
        s.commit()
    else:
        s.flush()
    return row
