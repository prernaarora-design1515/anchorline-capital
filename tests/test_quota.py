"""Zero-spend Gemini guard: caps, fallback, quota/billing errors, restart safety."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from google.genai import errors as gerr

from anchorline.signals.quota import (
    BILLING, CLIENT, DAILY_QUOTA, RATE_LIMITED, TRANSIENT, QuotaGuard, classify_error, pacific_day_start,
)
from newshelp import make_db

T0 = datetime(2026, 12, 15, 15, 0, tzinfo=timezone.utc)  # 07:00 Pacific


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def api_error(code, status, message):
    return gerr.ClientError(code, {"error": {"code": code, "status": status, "message": message}})


def guard(settings, clock, **over):
    for k, v in over.items():
        setattr(settings, k, v)
    return QuotaGuard(make_db(), settings, now=clock)


def test_free_tier_defaults(settings):
    assert settings.llm_daily_budget_usd == 0.0
    assert settings.gemini_model_triage_fallback and settings.gemini_model_decision_fallback


def test_classify_errors():
    assert classify_error(api_error(429, "RESOURCE_EXHAUSTED", "Quota exceeded for metric: generate_content_free_tier_requests, limit per day")) == DAILY_QUOTA
    assert classify_error(api_error(429, "RESOURCE_EXHAUSTED", "Requests per minute exceeded")) == RATE_LIMITED
    assert classify_error(api_error(403, "PERMISSION_DENIED", "FREE_TIER_VERIFICATION_REQUIRED")) == BILLING
    assert classify_error(api_error(402, "FAILED_PRECONDITION", "Prepay credits depleted")) == BILLING
    assert classify_error(api_error(400, "INVALID_ARGUMENT", "bad schema")) == CLIENT
    assert classify_error(TimeoutError("read timeout")) == TRANSIENT


def test_pacific_day_start():
    assert pacific_day_start(T0) == datetime(2026, 12, 15, 8, 0, tzinfo=timezone.utc)  # PST = UTC-8
    assert pacific_day_start(datetime(2026, 12, 15, 7, 59, tzinfo=timezone.utc)).day == 14


def test_rpd_cap_then_fallback_then_none(settings):
    clock = Clock(T0)
    g = guard(settings, clock, gemini_decision_rpd=2, gemini_decision_rpm=100, gemini_model_decision_fallback2="")
    for _ in range(2):
        assert g.pick("decision").model == settings.gemini_model_decision
        g.record("decision", settings.gemini_model_decision, input_tokens=1000, output_tokens=100)
        clock.t += timedelta(minutes=2)
    ch = g.pick("decision")
    assert ch.model == settings.gemini_model_decision_fallback
    assert ch.reasons[settings.gemini_model_decision] == "rpd_cap"
    for _ in range(2):
        g.record("decision", settings.gemini_model_decision_fallback)
        clock.t += timedelta(minutes=2)
    ch = g.pick("decision")
    assert ch.model is None and set(ch.reasons.values()) == {"rpd_cap"}
    clock.t = pacific_day_start(T0) + timedelta(days=1, minutes=1)  # quota day rolls over
    assert g.pick("decision").model == settings.gemini_model_decision


def test_rpm_cap_and_429_backoff(settings):
    clock = Clock(T0)
    g = guard(settings, clock, gemini_triage_rpm=2, gemini_triage_rpd=100)
    m = settings.gemini_model_triage
    g.record("triage", m)
    g.record("triage", m)
    assert g.blocked_reason("triage", m) == "rpm_cap"
    clock.t += timedelta(seconds=61)
    assert g.blocked_reason("triage", m) is None
    g.record("triage", m, error=api_error(429, "RESOURCE_EXHAUSTED", "rate limit per minute"))
    assert g.blocked_reason("triage", m) in ("rate_limited_backoff",)
    clock.t += timedelta(seconds=61)
    assert g.blocked_reason("triage", m) is None


def test_daily_quota_429_blocks_model_until_reset_and_survives_restart(settings):
    clock = Clock(T0)
    db = make_db()
    g = QuotaGuard(db, settings, now=clock)
    m = settings.gemini_model_decision
    g.record("decision", m, error=api_error(429, "RESOURCE_EXHAUSTED", "quota exceeded per day"))
    g2 = QuotaGuard(db, settings, now=clock)  # new process after a restart
    assert g2.blocked_reason("decision", m) == "daily_quota_exhausted"
    assert g2.pick("decision").model == settings.gemini_model_decision_fallback
    clock.t = pacific_day_start(T0) + timedelta(days=1, seconds=5)
    assert g2.blocked_reason("decision", m) is None


def test_billing_error_disables_all_llm_calls(settings):
    clock = Clock(T0)
    g = guard(settings, clock)
    g.record("triage", settings.gemini_model_triage, error=api_error(403, "PERMISSION_DENIED", "link a billing account"))
    assert g.pick("triage").model is None
    assert g.pick("decision").model is None


def test_zero_budget_never_blocks_on_shadow_cost_but_positive_budget_does(settings):
    clock = Clock(T0)
    g = guard(settings, clock, gemini_decision_rpm=1000, gemini_decision_rpd=1000)
    m = settings.gemini_model_decision
    g.record("decision", m, input_tokens=5_000_000, output_tokens=1_000_000)  # shadow ≈ $7.50
    assert g.blocked_reason("decision", m) is None  # budget 0 = free tier, shadow cost is not spend
    settings.llm_daily_budget_usd = 5.0
    assert g.blocked_reason("decision", m) == "budget_cap"


def test_thinking_tokens_counted_as_output(settings):
    clock = Clock(T0)
    g = guard(settings, clock)
    g.record("decision", settings.gemini_model_decision, input_tokens=1_000_000, output_tokens=0, thoughts_tokens=1_000_000)
    usage = g.usage_today()[settings.gemini_model_decision]
    assert usage["calls"] == 1
    assert abs(usage["shadow_cost_usd"] - (settings.price_decision_input_per_mtok + settings.price_decision_output_per_mtok)) < 1e-6


def test_third_decision_model_keeps_its_own_triage_caps_shared_across_roles(settings):
    clock = Clock(T0)
    g = guard(settings, clock, gemini_decision_rpd=1, gemini_decision_rpm=100, gemini_triage_rpd=3,
              gemini_triage_rpm=100, gemini_model_decision_fallback2=settings.gemini_model_triage_fallback)
    for m in (settings.gemini_model_decision, settings.gemini_model_decision_fallback):
        g.record("decision", m)
    ch = g.pick("decision")
    assert ch.model == settings.gemini_model_triage_fallback  # third model, judged on the triage caps (3/day)
    for _ in range(2):
        g.record("triage", settings.gemini_model_triage_fallback)
    g.record("decision", settings.gemini_model_triage_fallback)
    assert g.pick("decision").model is None  # triage + decision calls on that model count together
