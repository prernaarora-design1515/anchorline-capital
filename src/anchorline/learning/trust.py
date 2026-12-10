"""M7: learn which sources to trust from closed trades.

Method (Beta prior, explainable in one line): a source's trust is

    trust = (prior * N0 + sum(w_i * o_i)) / (N0 + sum(w_i))       clamped to [FLOOR, CEILING]

- prior: the source's starting trust (`sources.trust_prior`), worth N0 = 20 imaginary trades, so a few
  trades cannot swing it (hard shrinkage on small samples);
- o_i: the outcome of a trade the source supported, judged on the return in EXCESS of SPY over the same
  holding period (a market-wide move is not credited or blamed on the source):
  1 if excess > +0.25%, 0 if excess < -0.25%, 0.5 in between; if SPY is unavailable, the raw return is used
  and the note says so;
- w_i: the source's share of the credit (1/k when k sources supported the trade);
- a single update may move trust by at most MAX_STEP (0.05).

Each (source, trade) pair is applied once (unique key), and stores before/after, the returns, the
outcome and the weight, so every change can be traced to the trade that caused it.
Lower trust lowers the decision score (`signals.score.trust_factor`), so a source that keeps leading
wrong visibly stops trades from passing the threshold. Risk limits are never tuned automatically.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Callable

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from anchorline.db.models import Decision, NewsItem, Source, Trade, TrustUpdate
from anchorline.log import get_logger
from anchorline.timeutil import ensure_utc, utcnow

log = get_logger("anchorline.learning")
METHOD = "beta-prior-v1"
N0 = 20.0
FLOOR, CEILING = 0.20, 0.97
MAX_STEP = 0.05
FLAT_BAND = 0.0025  # +/-0.25% excess return counts as "flat"

SpyReturn = Callable[[datetime, datetime], "float | None"]


@dataclass
class LearnReport:
    trades: int = 0
    updates: int = 0
    skipped: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    changes: list[str] = field(default_factory=list)


def outcome_of(excess: float) -> float:
    if excess > FLAT_BAND:
        return 1.0
    if excess < -FLAT_BAND:
        return 0.0
    return 0.5


def trust_from(prior: float, evidence: list[tuple[float, float]]) -> float:
    """Posterior mean with the prior worth N0 trades; evidence = [(weight, outcome)]."""
    w = sum(x for x, _ in evidence)
    t = (prior * N0 + sum(x * o for x, o in evidence)) / (N0 + w)
    return min(CEILING, max(FLOOR, t))


def _supporting(s: Session, t: Trade) -> tuple[list[Source], str | None]:
    d = s.get(Decision, t.decision_id) if t.decision_id else None
    ids = list((d.news_item_ids or {}).get("ids", [])) if d else []
    if not ids:
        return [], None
    rows = s.execute(select(NewsItem, Source).join(Source, Source.id == NewsItem.source_id)
                     .where(NewsItem.id.in_(ids))).all()
    srcs = {src.id: src for _, src in rows}
    lead = max((n for n, _ in rows), key=lambda n: ensure_utc(n.published_at), default=None)
    return list(srcs.values()), (lead.event_type if lead else None)


def update_trust(sf: sessionmaker, *, spy_return: SpyReturn | None = None, now: datetime | None = None) -> LearnReport:
    """Apply every closed, real (not dry-run) trade not yet learned from. Safe to run any number of times."""
    now = ensure_utc(now or utcnow())
    rep = LearnReport()
    with sf() as s:
        done = {tid for (tid,) in s.execute(select(TrustUpdate.trade_id).distinct())}
        trades = s.scalars(select(Trade).where(Trade.status == "closed", Trade.dry_run.is_(False),
                                               Trade.return_pct.is_not(None)).order_by(Trade.exited_at, Trade.id)).all()
        todo = [t.id for t in trades if t.id not in done]
    for tid in todo:
        with sf() as s:
            t = s.get(Trade, tid)
            srcs, event = _supporting(s, t)
            if not srcs:
                rep.skipped["no_supporting_sources"] += 1
                continue
            ret = float(t.return_pct)
            spy = None
            if spy_return is not None and t.entered_at and t.exited_at:
                try:
                    spy = spy_return(ensure_utc(t.entered_at), ensure_utc(t.exited_at))
                except Exception as e:  # noqa: BLE001 - fall back to raw return, say so
                    log.warning("spy_return_failed", trade=tid, error=str(e)[:200])
            if spy is not None:
                t.spy_return_pct = Decimal(str(round(spy, 6)))
            excess = ret - spy if spy is not None else ret
            o = outcome_of(excess)
            w = 1.0 / len(srcs)
            rep.trades += 1
            for src in srcs:
                before = float(src.trust_score)
                hist = [(float(u.weight), float(u.outcome)) for u in
                        s.scalars(select(TrustUpdate).where(TrustUpdate.source_id == src.id))]
                target = trust_from(float(src.trust_prior), hist + [(w, o)])
                after = round(min(before + MAX_STEP, max(before - MAX_STEP, target)), 4)
                note = (f"trade {tid} {t.ticker}: return {ret:+.2%}"
                        + (f", SPY {spy:+.2%}, excess {excess:+.2%}" if spy is not None else ", SPY unavailable: raw return used")
                        + f" -> outcome {o:g}, weight {w:.2f}; trust {before:.3f} -> {after:.3f}")
                s.add(TrustUpdate(source_id=src.id, trade_id=tid, trust_before=Decimal(str(round(before, 4))),
                                  trust_after=Decimal(str(after)), trade_return=Decimal(str(round(ret, 6))),
                                  spy_return=None if spy is None else Decimal(str(round(spy, 6))),
                                  excess_return=Decimal(str(round(excess, 6))), outcome=Decimal(str(o)),
                                  weight=Decimal(str(round(w, 4))), event_type=event, method=METHOD, note=note,
                                  created_at=now))
                src.trust_score = Decimal(str(after))
                src.trust_reason = f"{METHOD}: {note}"[:1000]
                rep.updates += 1
                rep.changes.append(f"{src.key}: {note}")
            try:
                s.commit()
            except IntegrityError:  # another worker learned from this trade first
                s.rollback()
                rep.skipped["already_learned"] += 1
                continue
            log.info("trust_updated", trade=tid, sources=[x.key for x in srcs], outcome=o)
    return rep


def trust_history(s: Session, source_key: str | None = None) -> list[dict]:
    q = (select(TrustUpdate, Source.key, Trade.ticker).join(Source, Source.id == TrustUpdate.source_id)
         .join(Trade, Trade.id == TrustUpdate.trade_id).order_by(TrustUpdate.created_at, TrustUpdate.id))
    if source_key:
        q = q.where(Source.key == source_key)
    return [{"source": k, "trade_id": u.trade_id, "ticker": tk, "before": float(u.trust_before),
             "after": float(u.trust_after), "return": None if u.trade_return is None else float(u.trade_return),
             "spy": None if u.spy_return is None else float(u.spy_return),
             "excess": None if u.excess_return is None else float(u.excess_return), "outcome": float(u.outcome),
             "weight": float(u.weight), "event_type": u.event_type, "at": ensure_utc(u.created_at).isoformat(),
             "note": u.note} for u, k, tk in s.execute(q).all()]


def outcomes_by_event(s: Session) -> list[dict]:
    """Closed real trades grouped by the event type of their lead news. Shown only; never tunes limits."""
    rows = s.execute(select(TrustUpdate.trade_id, TrustUpdate.event_type, TrustUpdate.trade_return,
                            TrustUpdate.excess_return, TrustUpdate.outcome).distinct()).all()
    per: dict[str, dict] = {}
    seen = set()
    for tid, ev, r, x, o in rows:
        if tid in seen:
            continue
        seen.add(tid)
        g = per.setdefault(ev or "unknown", {"event_type": ev or "unknown", "trades": 0, "right": 0, "wrong": 0,
                                             "sum_return": 0.0, "sum_excess": 0.0})
        g["trades"] += 1
        g["right"] += int(float(o) == 1.0)
        g["wrong"] += int(float(o) == 0.0)
        g["sum_return"] += float(r or 0)
        g["sum_excess"] += float(x or 0)
    out = []
    for g in per.values():
        n = g["trades"]
        out.append({"event_type": g["event_type"], "trades": n, "right": g["right"], "wrong": g["wrong"],
                    "avg_return": g["sum_return"] / n, "avg_excess": g["sum_excess"] / n})
    return sorted(out, key=lambda g: -g["trades"])


def learned_count(s: Session) -> int:
    return s.scalar(select(func.count(func.distinct(TrustUpdate.trade_id)))) or 0
