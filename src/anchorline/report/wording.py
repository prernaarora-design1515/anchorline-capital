"""Optional LLM wording for the report's summary paragraph, with a plain-template fallback.

Safety:
- The model sees ONLY numbers, tickers and reason codes. No headlines, theses, URLs or any other text
  that came from news or from earlier model output, so news text cannot steer the report.
- Its output is checked: at most 600 characters, no links or addresses, and every number it writes must
  already appear in the facts. Anything else -> the template summary is used and the reason recorded.
- Free tier only, through the same quota guard as the signal engine (one call per report).
"""

from __future__ import annotations

import json
import re

from pydantic import BaseModel, Field

from anchorline.report.facts import number_tokens
from anchorline.report.render import template_summary

SYSTEM = (
    "You write the opening summary of a daily report for a paper-trading pilot. Use ONLY the JSON facts given. "
    "Write 2 to 4 plain sentences for a busy reader: what was bought and sold, why nothing happened if nothing did, "
    "the account result, and whether anything failed. Copy numbers exactly as they appear in the facts; do not "
    "compute new numbers, do not predict, do not give advice. No links, no lists, no headings."
)
NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")


class Summary(BaseModel):
    summary: str = Field(max_length=600)


def safe_view(f: dict) -> dict:
    """What the model may see: numbers, tickers, reason codes. Nothing that came from news or a model."""
    a = f.get("account") or {}
    r2 = lambda v: None if v is None else round(float(v), 2)  # noqa: E731
    return {
        "kind": f["kind"], "report_date": f["report_date"],
        "bought": [{"ticker": t["ticker"], "shares": t["entry_qty"], "price": r2(t["entry_price"]),
                    "planned_exit": t["planned_exit_date"]} for t in f["bought"]],
        "sold": [{"ticker": t["ticker"], "pnl": r2(t["realized_pnl"]), "return_pct": r2(t["return_pct"]),
                  "exit_reason": t["exit_reason"]} for t in f["sold"]],
        "open_positions": [t["ticker"] for t in f["open"]],
        "account": {"equity": r2(a.get("equity")), "cash": r2(a.get("cash")), "return_pct": r2(a.get("return_pct"))} if a else None,
        "completed_trades": f["track_record"]["completed"], "target_trades": f["track_record"]["target"],
        "decisions": f["decisions"]["total"], "skip_reasons": f["decisions"]["by_reason"],
        "problems": len(f["problems"]), "problem_areas": sorted({p["what"].split(" ")[0] for p in f["problems"]}),
    }


def check(text: str, allowed: set[str]) -> None:
    t = text.strip()
    if not t:
        raise ValueError("empty summary")
    if re.search(r"https?://|www\.|@", t):
        raise ValueError("summary contains a link or address")
    bad = [n for n in NUM_RE.findall(t) if n.rstrip(".,") not in allowed]
    if bad:
        raise ValueError(f"summary uses numbers not in the facts: {bad[:5]}")


def word_summary(f: dict, *, guard=None, llm=None, timeout_s: float = 30) -> tuple[str, str, str | None]:
    """Returns (summary, source 'llm'|'template', why the template was used)."""
    fallback = template_summary(f)
    if guard is None or llm is None:
        return fallback, "template", "no model configured"
    from anchorline.signals.llm import call_structured

    view = safe_view(f)
    allowed = number_tokens(view)

    def _check(parsed: Summary) -> None:
        check(parsed.summary, allowed)

    try:
        res = call_structured(guard, llm, role="triage", system=SYSTEM, payload=json.dumps(view, default=str),
                              out_model=Summary, check=_check, max_output_tokens=400, timeout_s=timeout_s)
    except Exception as e:  # noqa: BLE001 - wording is optional; the report must still go out
        return fallback, "template", f"model call failed: {type(e).__name__}: {str(e)[:150]}"
    if res.parsed is None:
        return fallback, "template", res.error
    return res.parsed.summary.strip(), "llm", None
