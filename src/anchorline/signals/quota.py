"""Zero-spend guard for every Gemini call (cost protection, docs/DECISIONS.md 2026-12-09).

Gemini runs on the FREE tier. Google does not tell the API caller whether a call was free or paid
(no such field or header is documented), so protection is layered:
1. The API key must belong to a Google project with NO billing account linked (SETUP.md; a project
   without billing cannot be charged; upgrading to paid needs linking billing + prepaying $5).
2. Our own per-model request caps (RPM and requests per Pacific day) at or below AI Studio's limits.
3. Error handling: a daily-quota 429 blocks that model until the quota resets (midnight Pacific);
   a per-minute 429 backs off; a 402/403 about billing or tier disables ALL LLM calls for the day;
   other 4xx are not retried.
4. Primary -> fallback model per role (each model has its own free quota). When everything is
   exhausted the caller gets None and must skip the entry. Exits never call the LLM.

State lives in `llm_usage` rows, so it survives a worker restart.
LLM_DAILY_BUDGET_USD = 0 means "free tier only": the logged cost is a shadow cost at paid prices
for information, never a real charge, and does not block. A value > 0 additionally caps the
shadow cost per day.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Callable
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from anchorline.db.models import LlmUsage
from anchorline.log import get_logger
from anchorline.timeutil import ensure_utc, utcnow

log = get_logger("anchorline.llm.quota")
PACIFIC = ZoneInfo("America/Los_Angeles")

# error classes stored as the prefix of llm_usage.error
DAILY_QUOTA = "daily_quota"
RATE_LIMITED = "rate_limited"
BILLING = "billing_or_tier"
CLIENT = "client_error"
TRANSIENT = "transient"
BLOCKED = "blocked_by_guard"


def classify_error(exc: BaseException) -> str:
    """Map a google-genai (or transport) error to one of the classes above."""
    code = getattr(exc, "code", None)
    status = str(getattr(exc, "status", "") or "").upper()
    text = f"{status} {getattr(exc, 'message', '')} {exc}".lower()
    if code == 429 or "resource_exhausted" in text:
        daily = any(w in text for w in ("per day", "perday", "daily", "quota_exceeded", "requests_per_day"))
        return DAILY_QUOTA if daily else RATE_LIMITED
    if code == 402 or "billing" in text or "free_tier" in text or "prepay" in text:
        return BILLING
    if isinstance(code, int) and 400 <= code < 500:
        return CLIENT
    return TRANSIENT


def pacific_day_start(now: datetime) -> datetime:
    """Free-tier daily quotas reset at midnight Pacific time (aistudio.google.com/docs/rate-limits)."""
    local = ensure_utc(now).astimezone(PACIFIC)
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return start.astimezone(ZoneInfo("UTC"))


@dataclass
class Choice:
    model: str | None
    reasons: dict[str, str] = field(default_factory=dict)  # model -> why it was not usable


class QuotaGuard:
    def __init__(self, sf: sessionmaker, settings, now: Callable[[], datetime] = utcnow):
        self.sf, self.s, self.now = sf, settings, now

    def _models(self, role: str) -> list[str]:
        if role == "triage":
            return [self.s.gemini_model_triage, self.s.gemini_model_triage_fallback]
        if role == "decision":
            ms = [self.s.gemini_model_decision, self.s.gemini_model_decision_fallback,
                  getattr(self.s, "gemini_model_decision_fallback2", "")]
            return [m for i, m in enumerate(ms) if m and m not in ms[:i]]
        raise ValueError(f"unknown LLM role {role!r}")

    def _limits(self, role: str, model: str | None = None) -> tuple[int, int]:
        """Caps belong to the MODEL (Google counts per model): a triage model used as a decision fallback
        keeps the triage caps, and its calls for both roles count together."""
        triage_models = {self.s.gemini_model_triage, self.s.gemini_model_triage_fallback}
        if role == "triage" or (model is not None and model in triage_models):
            return self.s.gemini_triage_rpm, self.s.gemini_triage_rpd
        return self.s.gemini_decision_rpm, self.s.gemini_decision_rpd

    def blocked_reason(self, role: str, model: str) -> str | None:
        now = ensure_utc(self.now())
        day0 = pacific_day_start(now)
        rpm, rpd = self._limits(role, model)
        sent = (LlmUsage.error.is_(None)) | (~LlmUsage.error.like(f"{BLOCKED}%"))
        with self.sf() as s:
            billing = s.scalar(select(func.count()).select_from(LlmUsage).where(
                LlmUsage.created_at >= day0, LlmUsage.error.like(f"{BILLING}%")))
            if billing:
                return "billing_or_tier_error_today"
            if s.scalar(select(func.count()).select_from(LlmUsage).where(
                    LlmUsage.model == model, LlmUsage.created_at >= day0, LlmUsage.error.like(f"{DAILY_QUOTA}%"))):
                return "daily_quota_exhausted"
            day_n = s.scalar(select(func.count()).select_from(LlmUsage).where(
                LlmUsage.model == model, LlmUsage.created_at >= day0, sent))
            if day_n >= rpd:
                return "rpd_cap"
            minute_n = s.scalar(select(func.count()).select_from(LlmUsage).where(
                LlmUsage.model == model, LlmUsage.created_at >= now - timedelta(seconds=60), sent))
            if minute_n >= rpm:
                return "rpm_cap"
            recent_429 = s.scalar(select(func.count()).select_from(LlmUsage).where(
                LlmUsage.model == model, LlmUsage.created_at >= now - timedelta(seconds=60),
                LlmUsage.error.like(f"{RATE_LIMITED}%")))
            if recent_429:
                return "rate_limited_backoff"
            budget = float(self.s.llm_daily_budget_usd)
            if budget > 0:
                spent = s.scalar(select(func.coalesce(func.sum(LlmUsage.cost_usd), 0)).where(
                    LlmUsage.created_at >= day0)) or 0
                if float(spent) >= budget:
                    return "budget_cap"
        return None

    def pick(self, role: str, skip: frozenset[str] | set[str] = frozenset()) -> Choice:
        """First usable model for this role (primary, then fallback), or model=None.
        `skip`: models this call already found overloaded (HTTP 503/timeouts)."""
        ch = Choice(None)
        for m in self._models(role):
            why = "unavailable_this_call" if m in skip else self.blocked_reason(role, m)
            if why is None:
                ch.model = m
                break
            ch.reasons[m] = why
        if ch.model is None:
            log.warning("llm_all_models_blocked", role=role, reasons=ch.reasons)
        return ch

    def prices(self, role: str) -> tuple[float, float]:
        return ((self.s.price_triage_input_per_mtok, self.s.price_triage_output_per_mtok) if role == "triage"
                else (self.s.price_decision_input_per_mtok, self.s.price_decision_output_per_mtok))

    def shadow_cost(self, role: str, input_tokens: int, output_tokens: int) -> Decimal:
        pin, pout = self.prices(role)
        return (Decimal(str(input_tokens)) * Decimal(str(pin)) + Decimal(str(output_tokens)) * Decimal(str(pout)))             / Decimal(1_000_000)

    def record(self, role: str, model: str, *, input_tokens: int = 0, output_tokens: int = 0,
               thoughts_tokens: int = 0, error: BaseException | None = None, decision_id: int | None = None,
               latency_ms: int | None = None, prompt_version: str | None = None, request_hash: str | None = None,
               run_id: int | None = None) -> str | None:
        """Write one llm_usage row. Thinking tokens are billed as output, so the shadow cost counts them."""
        cls = classify_error(error) if error is not None else None
        pin, pout = self.prices(role)
        with self.sf() as s:
            s.add(LlmUsage(created_at=ensure_utc(self.now()), purpose=role, model=model, input_tokens=input_tokens,
                           output_tokens=output_tokens, thoughts_tokens=thoughts_tokens,
                           cost_usd=self.shadow_cost(role, input_tokens, output_tokens + thoughts_tokens),
                           ok=error is None, error=(f"{cls}: {str(error)[:300]}" if error is not None else None),
                           decision_id=decision_id, latency_ms=latency_ms, prompt_version=prompt_version,
                           price_in_per_mtok=Decimal(str(pin)), price_out_per_mtok=Decimal(str(pout)),
                           request_hash=request_hash, run_id=run_id))
            s.commit()
        log.info("llm_call", role=role, model=model, ok=error is None, error_class=cls,
                 input_tokens=input_tokens, output_tokens=output_tokens, thoughts_tokens=thoughts_tokens)
        return cls

    def usage_today(self) -> dict:
        day0 = pacific_day_start(self.now())
        with self.sf() as s:
            rows = s.execute(select(LlmUsage.model, func.count(), func.coalesce(func.sum(LlmUsage.cost_usd), 0))
                             .where(LlmUsage.created_at >= day0).group_by(LlmUsage.model)).all()
        return {m: {"calls": n, "shadow_cost_usd": float(c)} for m, n, c in rows}
