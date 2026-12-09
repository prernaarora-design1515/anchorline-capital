"""The documented score (docs/M2_PLAN.md §4). Pure functions; every factor is stored with the decision.

    score = conviction × T × P × F × C × S      buy proposal only if action=buy and score ≥ threshold
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

THRESHOLD = 0.55


@dataclass
class ScoreParams:
    threshold: float = THRESHOLD
    corroboration_bonus: float = 0.05
    priced_free_move: float = 0.02  # excess move (vs SPY) with no penalty
    priced_zero_move: float = 0.08  # excess move at which P reaches 0
    partly_priced_factor: float = 0.8
    fresh_full_hours: float = 1.0
    fresh_floor_hours: float = 4.0
    fresh_floor: float = 0.7
    conflict_factor: float = 0.7
    weak_source_trust: float = 0.7
    weak_source_factor: float = 0.85


def trust_factor(cited_trusts: list[float], distinct_sources: int, p: ScoreParams) -> float:
    if not cited_trusts:
        return 0.0
    t = 0.5 + 0.5 * max(cited_trusts)
    if distinct_sources >= 2:
        t += p.corroboration_bonus
    return min(1.0, t)


def priced_in_factor(excess_move: float | None, priced_in: str, p: ScoreParams) -> float:
    if priced_in == "fully":
        return 0.0
    r = excess_move or 0.0
    if r <= p.priced_free_move:
        f = 1.0
    elif r >= p.priced_zero_move:
        f = 0.0
    else:
        f = 1.0 - (r - p.priced_free_move) / (p.priced_zero_move - p.priced_free_move)
    if priced_in == "partly":
        f *= p.partly_priced_factor
    return f


def freshness_factor(age_hours: float, p: ScoreParams) -> float:
    if age_hours <= p.fresh_full_hours:
        return 1.0
    if age_hours >= p.fresh_floor_hours:
        return p.fresh_floor
    span = p.fresh_floor_hours - p.fresh_full_hours
    return 1.0 - (1.0 - p.fresh_floor) * (age_hours - p.fresh_full_hours) / span


def conflict_factor(has_conflict: bool, p: ScoreParams) -> float:
    return p.conflict_factor if has_conflict else 1.0


def weak_source_factor(cited_trusts: list[float], distinct_sources: int, p: ScoreParams) -> float:
    if distinct_sources == 1 and cited_trusts and max(cited_trusts) < p.weak_source_trust:
        return p.weak_source_factor
    return 1.0


@dataclass
class Score:
    conviction: float
    T: float
    P: float
    F: float
    C: float
    S: float
    score: float
    threshold: float
    passes: bool

    def as_dict(self) -> dict:
        return {k: (round(v, 6) if isinstance(v, float) else v) for k, v in asdict(self).items()}


def compute(*, conviction: float, cited_trusts: list[float], distinct_sources: int, excess_move: float | None,
            priced_in: str, age_hours: float, has_conflict: bool, action: str, p: ScoreParams | None = None) -> Score:
    p = p or ScoreParams()
    T = trust_factor(cited_trusts, distinct_sources, p)
    P = priced_in_factor(excess_move, priced_in, p)
    F = freshness_factor(age_hours, p)
    C = conflict_factor(has_conflict, p)
    S = weak_source_factor(cited_trusts, distinct_sources, p)
    s = conviction * T * P * F * C * S
    return Score(conviction, T, P, F, C, S, s, p.threshold, action == "buy" and s >= p.threshold)
