"""Human-readable output of a signal run: every decision with its reason, links and times, plus LLM usage."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from anchorline.db.models import Decision, NewsItem, Source
from anchorline.signals.pipeline import RunReport
from anchorline.signals.quota import QuotaGuard
from anchorline.timeutil import ensure_utc, fmt_triple


def format_run(sf: sessionmaker, rep: RunReport, guard: QuotaGuard | None = None, max_rows: int = 40) -> str:
    lines = [f"Signal run #{rep.run_id} ({rep.mode}). Orders placed: 0 (M2 only proposes)."]
    lines.append("Counts: " + (", ".join(f"{k}={v}" for k, v in sorted(rep.counts.items())) or "none"))
    with sf() as s:
        rows = s.scalars(select(Decision).where(Decision.run_id == rep.run_id).order_by(
            (Decision.action == "buy").desc(), Decision.score.desc().nulls_last(), Decision.id)).all()
        for d in rows[:max_rows]:
            ids = (d.news_item_ids or {}).get("ids", [])
            news = s.execute(select(NewsItem, Source).join(Source, Source.id == NewsItem.source_id)
                             .where(NewsItem.id.in_(ids))).all()
            tag = "PROPOSE BUY" if d.action == "buy" and d.status == "proposed" else f"{d.status.upper()}"
            lines.append("")
            lines.append(f"[{tag}] {d.ticker}  stage={d.stage}  score={d.score if d.score is not None else '-'}"
                         f"  conviction={d.conviction if d.conviction is not None else '-'}")
            lines.append(f"  reason: {d.reason}")
            if d.thesis:
                lines.append(f"  thesis: {d.thesis}")
                lines.append(f"  invalidation: {d.invalidation}")
                lines.append(f"  plan: hold {d.planned_holding_days} day(s); ref {d.reference_price}; "
                             f"stop {d.stop_price} (-{d.stop_loss_pct}%); target {d.take_profit_price} (+{d.take_profit_pct}%)")
            if d.components:
                c = d.components
                lines.append("  score = conviction {conviction} x T {T} x P {P} x F {F} x C {C} x S {S}".format(
                    **{k: c.get(k) for k in ("conviction", "T", "P", "F", "C", "S")}))
            for ni, src in news:
                t = fmt_triple(ensure_utc(ni.published_at)) if ni.published_at else {}
                lines.append(f"  news #{ni.id} [{src.name}, trust {float(src.trust_score):.2f}] {ni.headline[:140]}")
                lines.append(f"    {ni.url}")
                lines.append(f"    published {t.get('utc')} | {t.get('ist')} | {t.get('et')}")
        if len(rows) > max_rows:
            lines.append(f"\n... {len(rows) - max_rows} more decisions in the database (run_id={rep.run_id}).")
    if guard is not None:
        lines.append("")
        lines.append("Gemini usage today (Pacific quota day). Free tier: real cost $0; shadow = paid-tier price:")
        usage = guard.usage_today()
        if not usage:
            lines.append("  no calls")
        for model, u in usage.items():
            lines.append(f"  {model}: {u['calls']} calls, shadow ${u['shadow_cost_usd']:.4f}")
    return "\n".join(lines)
