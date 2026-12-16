"""The M2 funnel: rules -> triage (cheap model) -> market context -> decision (strong model) -> score.

Every evaluated candidate ends in exactly one `decisions` row per (ticker, story group, mode),
including every skip and its reason. Problems that are temporary and not about the news itself
(LLM quota exhausted, entry window closed, ticker not verified yet, already held) are only counted
on the run, so the candidate is reconsidered on the next run while it is still fresh.

M2 never places orders. A row with action=buy, status=proposed is a proposal for the M3 risk engine.
Replay mode (`mode=replay`) evaluates recent stored news for demonstration; M3 ignores replay rows.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from anchorline.db.models import Decision, SignalRun
from anchorline.log import get_logger
from anchorline.risk.engine import price_anchor
from anchorline.signals import score as scoring
from anchorline.signals.injection import suspicious
from anchorline.signals.llm import LlmClient, call_structured
from anchorline.signals.market import MarketContext, MarketData, MarketDataError
from anchorline.signals.prompts import DECISION_SYSTEM, PROMPT_VERSION, TRIAGE_SYSTEM, decision_payload, triage_payload
from anchorline.signals.quota import QuotaGuard
from anchorline.signals.rules import (
    BLOCKING_EVENTS, ENTRY_EVENTS, PoolItem, insider_purchase_usd, is_fresh, load_macro, load_pool,
)
from anchorline.signals.schemas import (
    DecisionOut, TriageBatch, check_against_input, check_triage_against_input,
)
from anchorline.timeutil import ensure_utc, utcnow

log = get_logger("anchorline.signals")


@dataclass
class SignalParams:
    freshness_hours: float = 4.0
    lookback_hours: float = 24.0  # pool of stored news considered per run (replay: --replay-hours)
    negative_lookback_hours: float = 72.0
    conflict_lookback_hours: float = 24.0
    insider_min_usd: float = 100_000.0
    triage_batch: int = 10
    triage_min_confidence: float = 0.5
    max_candidates_per_run: int = 30
    max_spread_bps: float = 50.0
    max_quote_age_s: float = 60.0
    max_trade_age_s: float = 120.0  # same rule as the risk engine (risk.engine.price_anchor)
    price_from_last_trade_when_wide: bool = True
    macro_context: bool = True
    triage_max_tokens: int = 1500
    decision_max_tokens: int = 2500
    triage_timeout_s: float = 30.0
    decision_timeout_s: float = 60.0
    score: scoring.ScoreParams = field(default_factory=scoring.ScoreParams)


@dataclass
class RunReport:
    run_id: int | None = None
    mode: str = "live"
    counts: Counter = field(default_factory=Counter)
    proposals: list[int] = field(default_factory=list)
    decided: list[int] = field(default_factory=list)


@dataclass
class Candidate:
    ticker: str
    group: str
    items: list[PoolItem]
    flagged: dict[int, str] = field(default_factory=dict)  # item id -> suspicious snippet
    triage: dict[str, Any] | None = None
    market: MarketContext | None = None

    @property
    def lead(self) -> PoolItem:
        return max(self.items, key=lambda i: (i.trust, i.published_at))

    @property
    def newest(self) -> datetime:
        return max(i.published_at for i in self.items)


def _money(x: float | None) -> Decimal | None:
    return None if x is None else Decimal(str(x)).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


class Funnel:
    def __init__(self, sf: sessionmaker, settings, llm: LlmClient | None, market: MarketData | None, *,
                 now: datetime | None = None, mode: str = "live", params: SignalParams | None = None,
                 holdings: set[str] | None = None, open_orders: set[str] | None = None,
                 window_reason: str | None = None, prev_close: datetime | None = None, guard: QuotaGuard | None = None,
                 real_clock: bool | None = None):
        self.sf, self.s, self.llm, self.market = sf, settings, llm, market
        self.now = ensure_utc(now or utcnow())
        # Live runs the worker starts judge quote ages on real time; a test or replay with a fixed `now` keeps it.
        self._real_clock = (now is None) if real_clock is None else real_clock
        self.mode, self.p = mode, params or SignalParams()
        self.holdings, self.open_orders = set(holdings or ()), set(open_orders or ())
        self.window_reason, self.prev_close = window_reason, prev_close
        self.guard = guard or QuotaGuard(sf, settings, now=lambda: self.now)
        self.rep = RunReport(mode=mode)
        self.pol = None  # policy in force, loaded at the start of run() (M6 squad conditions)

    def _clock(self) -> datetime:
        """Real time for live runs the worker starts (a run can take minutes); a given `now` is kept as is."""
        return max(self.now, utcnow()) if self._real_clock and self.mode == "live" else self.now

    def _apply_policy(self, pool: list[PoolItem]) -> list[PoolItem]:
        """Squad conditions: drop items from banned sources, cap a source's trust where the squad said so."""
        pol = self.pol
        if pol is None:
            return pool
        out = []
        for it in pool:
            if it.source_key in pol.banned_sources:
                continue
            cap = pol.source_trust_caps.get(it.source_key)
            if cap is not None and it.trust > cap:
                it.trust = cap
            out.append(it)
        return out

    # ------------------------------------------------------------------ storage
    def _store(self, cand: Candidate, *, stage: str, action: str, status: str, reason: str, **fields) -> int | None:
        with self.sf() as s:
            row = Decision(created_at=self.now, ticker=cand.ticker, dedup_group=cand.group, mode=self.mode,
                           stage=stage, action=action, status=status, reason=reason[:2000],
                           news_item_ids={"ids": fields.pop("cited", None) or [i.id for i in cand.items]},
                           stage_detail=cand.triage, run_id=self.rep.run_id,
                           payload={"flagged": {str(k): v for k, v in cand.flagged.items()}} if cand.flagged else None,
                           **fields)
            s.add(row)
            try:
                s.commit()
            except IntegrityError:  # another run decided it first: exactly-once holds
                s.rollback()
                self.rep.counts["already_decided_race"] += 1
                return None
            self.rep.decided.append(row.id)
            self.rep.counts[f"{stage}:{status}"] += 1
            if action == "buy" and status == "proposed":
                self.rep.proposals.append(row.id)
            return row.id

    def _skip(self, cand: Candidate, stage: str, reason: str, **fields) -> None:
        self._store(cand, stage=stage, action="skip", status="skipped", reason=reason, **fields)
        log.info("signal_skip", ticker=cand.ticker, group=cand.group, stage=stage, reason=reason)

    # ------------------------------------------------------------------ stage 0
    def _candidates(self, s: Session) -> list[Candidate]:
        since = self.now - timedelta(hours=self.p.lookback_hours)
        pool = self._apply_policy(load_pool(s, since=since, until=self.now))
        groups: dict[tuple[str, str], list[PoolItem]] = defaultdict(list)
        for it in pool:
            groups[(it.ticker, it.group)].append(it)
        decided = set(s.execute(select(Decision.ticker, Decision.dedup_group).where(Decision.mode == self.mode)).all())
        neg_since = self.now - timedelta(hours=self.p.negative_lookback_hours)
        blocking = {it.ticker for it in load_pool(s, since=neg_since, until=self.now) if it.event_type in BLOCKING_EVENTS}
        out = []
        for (ticker, group), items in sorted(groups.items()):
            if (ticker, group) in decided:
                self.rep.counts["already_decided"] += 1
                continue
            c = Candidate(ticker, group, sorted(items, key=lambda i: i.published_at))
            c.flagged = {i.id: f for i in items if (f := suspicious(i.headline, i.summary, i.body))}
            lead = c.lead
            if lead.eligible is None:
                self.rep.counts["rules:unverified_ticker"] += 1  # re-checked once Alpaca verifies it
                continue
            if lead.eligible is False:
                self._skip(c, "rules", f"ticker_ineligible:{lead.ineligible_reason}")
                continue
            if not is_fresh(c.newest, self.now, self.p.freshness_hours, self.prev_close):
                self._skip(c, "rules", "stale")
                continue
            events = {i.event_type for i in items}
            if not events & ENTRY_EVENTS:
                self._skip(c, "rules", f"event_not_tradeable:{','.join(sorted(e or 'none' for e in events))}")
                continue
            if events <= {"insider_purchase"} and max(insider_purchase_usd(i.meta) for i in items) < self.p.insider_min_usd:
                self._skip(c, "rules", "insider_purchase_below_min")
                continue
            if ticker in blocking:
                self._skip(c, "rules", "conflict_negative_event")
                continue
            if len(c.flagged) == len(items):
                self._skip(c, "rules", "suspected_injection")
                continue
            pol = self.pol
            if pol is not None and (ticker in pol.banned_tickers or (pol.allowed_tickers and ticker not in pol.allowed_tickers)):
                self._skip(c, "rules", "policy_ticker_restricted")
                continue
            if ticker in self.holdings or ticker in self.open_orders:
                self.rep.counts["rules:already_held"] += 1
                continue
            out.append(c)
        # Most trustworthy and freshest first, so a quota or per-run cap cuts the weakest.
        out.sort(key=lambda c: (-c.lead.trust, -c.newest.timestamp()))
        if len(out) > self.p.max_candidates_per_run:
            self.rep.counts["rules:deferred_run_cap"] += len(out) - self.p.max_candidates_per_run
            out = out[: self.p.max_candidates_per_run]
        return out

    # ------------------------------------------------------------------ stage 1
    def _triage(self, cands: list[Candidate]) -> list[Candidate]:
        survivors = []
        for i in range(0, len(cands), self.p.triage_batch):
            batch = cands[i : i + self.p.triage_batch]
            view = [{"candidate_id": n, "ticker": c.ticker, "item": c.lead.as_row()} for n, c in enumerate(batch)]
            allowed = set(range(len(batch)))
            res = call_structured(self.guard, self.llm, role="triage", system=TRIAGE_SYSTEM,
                                  payload=triage_payload(view), out_model=TriageBatch,
                                  check=lambda b: check_triage_against_input(b, allowed),
                                  max_output_tokens=self.p.triage_max_tokens, timeout_s=self.p.triage_timeout_s,
                                  run_id=self.rep.run_id)
            if res.parsed is None:
                if res.error and res.error.startswith("invalid_llm_output"):
                    for c in batch:
                        self._store(c, stage="triage", action="skip", status="rejected", reason="invalid_llm_output",
                                    model=res.model, prompt_version=PROMPT_VERSION, llm_raw=res.raw,
                                    validation_error=res.error)
                else:  # quota / unavailable: retry next run while still fresh
                    self.rep.counts["triage:" + (res.error or "error").split(":")[0]] += len(batch)
                continue
            by_id = {t.candidate_id: t for t in res.parsed.items}
            for n, c in enumerate(batch):
                t = by_id.get(n)
                if t is None:
                    self._skip(c, "triage", "triage_missing_from_output", model=res.model, prompt_version=PROMPT_VERSION)
                    continue
                c.triage = {**t.model_dump(), "model": res.model}
                ok = (t.material and t.direction == "up" and t.novelty != "repeat"
                      and t.confidence >= self.p.triage_min_confidence)
                if ok:
                    survivors.append(c)
                else:
                    why = ("not_material" if not t.material else f"direction_{t.direction}" if t.direction != "up"
                           else "repeat_news" if t.novelty == "repeat" else "low_confidence")
                    self._skip(c, "triage", f"{why}: {t.reason}", model=res.model, prompt_version=PROMPT_VERSION)
        return survivors

    # ------------------------------------------------------------------ stage 2
    def _market(self, c: Candidate) -> bool:
        try:
            m = self.market.context(c.ticker, c.newest, self.now)
        except MarketDataError as e:
            self._skip(c, "market", f"no_market_data: {str(e)[:200]}")
            return False
        c.market = m
        # Live: judge quote age on the real clock (self.now is fixed when the run starts, and a run can take
        # minutes). Replay: quote age is not checked, as before.
        live = self.mode == "live"
        now = self._clock()
        inf = float("inf")
        pa = price_anchor(m.bid, m.ask, m.quote_time if live else (m.quote_time or now), m.last,
                          m.last_time if live else (m.last_time or now), now,
                          max_spread_bps=self.p.max_spread_bps,
                          max_quote_age_s=self.p.max_quote_age_s if live else inf,
                          max_trade_age_s=self.p.max_trade_age_s if live else inf,
                          allow_last_trade=self.p.price_from_last_trade_when_wide)
        m.priced_from = pa.source
        view = m.view(now)
        if not pa.present:
            self._skip(c, "market", "stale_quote:missing_or_crossed", market_context=view)
            return False
        if pa.price is None and not pa.fresh:
            self._skip(c, "market", f"stale_quote:{pa.age_s if pa.age_s is None else round(pa.age_s)}s",
                       market_context=view)
            return False
        if pa.price is None:
            self._skip(c, "market", f"wide_spread:{pa.spread_bps}bps", market_context=view)
            return False
        if m.ref_price is None or m.last is None:
            self._skip(c, "market", "no_market_data:no_reference_or_last_price", market_context=view)
            return False
        return True

    # ------------------------------------------------------------------ stage 3
    def _conflicts(self, s: Session, ticker: str) -> list[PoolItem]:
        since = self.now - timedelta(hours=self.p.conflict_lookback_hours)
        rows = s.scalars(select(Decision).where(Decision.ticker == ticker, Decision.stage == "triage",
                                                Decision.created_at >= since)).all()
        ids = {i for d in rows if (d.stage_detail or {}).get("direction") == "down" for i in (d.news_item_ids or {}).get("ids", [])}
        if not ids:
            return []
        pool = load_pool(s, since=self.now - timedelta(hours=self.p.negative_lookback_hours), until=self.now)
        return [p for p in pool if p.id in ids and p.ticker == ticker]

    def _decide(self, c: Candidate, macro: list[dict]) -> None:
        with self.sf() as s:
            conflicting = self._conflicts(s, c.ticker)
            since = self.now - timedelta(hours=self.p.lookback_hours)
            same_ticker = [p for p in self._apply_policy(load_pool(s, since=since, until=self.now)) if p.ticker == c.ticker]
        items = {i.id: i for i in c.items}
        for p in same_ticker:  # other recent items about the same stock, so the model sees the whole picture
            if p.event_type not in BLOCKING_EVENTS and p.id not in {x.id for x in conflicting}:
                items.setdefault(p.id, p)
        items_l = sorted(items.values(), key=lambda i: i.published_at)[-8:]
        allowed = {i.id for i in items_l}
        policy = {"long_only": True, "max_holding_days": 3, "entry_day_counts_as_day_1": True,
                  "stop_loss_pct_range": [1, 10], "take_profit_pct_range": [1, 25],
                  "freshness_hours": self.p.freshness_hours,
                  "standing_instructions_from_owners": list(self.pol.standing_instructions) if self.pol else []}
        payload = decision_payload(ticker=c.ticker, items=[i.as_row() for i in items_l],
                                   market=c.market.view(self._clock()), conflicting=[i.as_row() for i in conflicting],
                                   holdings=sorted(self.holdings), macro=macro if self.p.macro_context else [],
                                   policy=policy)
        res = call_structured(self.guard, self.llm, role="decision", system=DECISION_SYSTEM, payload=payload,
                              out_model=DecisionOut,
                              check=lambda d: check_against_input(d, ticker=c.ticker, allowed_ids=allowed,
                                                                  had_conflicts=bool(conflicting)),
                              max_output_tokens=self.p.decision_max_tokens, timeout_s=self.p.decision_timeout_s,
                              run_id=self.rep.run_id)
        mview = c.market.view(self._clock())
        if res.parsed is None:
            if res.error and res.error.startswith("invalid_llm_output"):
                self._store(c, stage="decision", action="skip", status="rejected", reason="invalid_llm_output",
                            model=res.model, prompt_version=PROMPT_VERSION, llm_raw=res.raw,
                            validation_error=res.error, market_context=mview)
            else:
                self.rep.counts["decision:" + (res.error or "error").split(":")[0]] += 1
            return
        d: DecisionOut = res.parsed
        cited = [items[i] for i in d.news_item_ids]
        trusts = [i.trust for i in cited]
        distinct = len({i.source_id for i in cited})
        age_h = (self.now - max(i.published_at for i in cited)).total_seconds() / 3600
        sc = scoring.compute(conviction=d.conviction, cited_trusts=trusts, distinct_sources=distinct,
                             excess_move=c.market.excess_move, priced_in=d.priced_in, age_hours=age_h,
                             has_conflict=bool(conflicting), action=d.action, p=self.p.score)
        entry_ref = (c.market.last if c.market.priced_from == "iex_last_trade" else c.market.ask) or c.market.last
        common = dict(
            conviction=Decimal(str(round(d.conviction, 4))), score=Decimal(str(round(sc.score, 4))),
            thesis=d.thesis, invalidation=d.invalidation, planned_holding_days=d.planned_holding_days,
            reference_price=_money(entry_ref), stop_loss_pct=Decimal(str(d.stop_loss_pct)),
            take_profit_pct=Decimal(str(d.take_profit_pct)),
            stop_price=_money(entry_ref * (1 - d.stop_loss_pct / 100)) if entry_ref else None,
            take_profit_price=_money(entry_ref * (1 + d.take_profit_pct / 100)) if entry_ref else None,
            catalyst=d.catalyst, priced_in=d.priced_in, conflicts=d.conflicts, model=res.model,
            prompt_version=PROMPT_VERSION, llm_raw=res.raw, market_context=mview,
            components={**sc.as_dict(), "cited_trusts": trusts, "distinct_sources": distinct,
                        "age_hours": round(age_h, 3), "excess_move": c.market.excess_move,
                        "conflicting_ids": [i.id for i in conflicting]},
            cited=d.news_item_ids,
        )
        flagged_cited = [i for i in d.news_item_ids if i in c.flagged]
        if d.action == "buy" and flagged_cited and len(flagged_cited) == len(d.news_item_ids):
            self._store(c, stage="decision", action="skip", status="skipped", reason="suspected_injection", **common)
        elif d.action == "skip":
            self._store(c, stage="decision", action="skip", status="skipped", reason=f"model_skip: {d.skip_reason}", **common)
        elif not sc.passes:
            self._store(c, stage="decision", action="skip", status="skipped",
                        reason=f"below_threshold: score {sc.score:.3f} < {sc.threshold}", **common)
        else:
            self._store(c, stage="decision", action="buy", status="proposed",
                        reason=f"score {sc.score:.3f} >= {sc.threshold}", **common)

    # ------------------------------------------------------------------ run
    def run(self) -> RunReport:
        with self.sf() as s:
            run = SignalRun(started_at=self.now, mode=self.mode)
            s.add(run)
            s.commit()
            self.rep.run_id = run.id
        try:
            with self.sf() as s:
                from anchorline.risk.policy import current

                self.pol = current(s, now=self.now)[0]
                cands = self._candidates(s)
                macro = load_macro(s, since=self.now - timedelta(hours=24), until=self.now)
            self.rep.counts["candidates"] = len(cands)
            if self.mode == "live" and self.window_reason:
                self.rep.counts[f"window_closed:{self.window_reason}"] += len(cands)
                cands = []
            if cands and self.llm is None:
                self.rep.counts["no_llm_configured"] += len(cands)
                cands = []
            for c in self._triage(cands) if cands else []:
                if self.market is None:
                    self.rep.counts["no_market_data_configured"] += 1
                    continue
                if self._market(c):
                    self._decide(c, macro)
            ok, err = True, None
        except Exception as e:  # noqa: BLE001 - recorded on the run row; the worker keeps going
            ok, err = False, f"{type(e).__name__}: {str(e)[:500]}"
            log.error("signal_run_failed", error=err)
        with self.sf() as s:
            run = s.get(SignalRun, self.rep.run_id)
            run.finished_at, run.ok, run.error = utcnow(), ok, err
            run.counts = dict(self.rep.counts) | {"proposals": len(self.rep.proposals)}
            s.commit()
        if not ok:
            raise RuntimeError(err)
        return self.rep


def run_signals(sf: sessionmaker, settings, llm: LlmClient | None, market: MarketData | None, **kw) -> RunReport:
    return Funnel(sf, settings, llm, market, **kw).run()
