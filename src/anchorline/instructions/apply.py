"""Deterministic part of M6: proposed changes -> a validated new policy, plus what was NOT done and why.

Rules:
- A change counts only if its `quote` appears in the sender's new text (not quoted/forwarded text).
- Every value is checked by `Policy` (the pilot rules are hard bounds). A value outside them is refused,
  and the reply says so; the policy keeps its current value (the cautious reading).
- Lowering the position cap also lowers the trim trigger and new-position size so they stay below it.
- A future start time is honoured only for changes that make the pilot more cautious, which are applied
  at once (being cautious early is safe). Loosening changes with a future start are not applied.
- "Sell everything" also pauses new buying unless the same email explicitly says to keep buying.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, time
from typing import Any

from pydantic import ValidationError

from anchorline.instructions.quoting import appears_in
from anchorline.instructions.schema import INT_FIELDS, LIST_FIELDS, NUMBER_FIELDS, Action, FieldChange
from anchorline.risk.policy import TICKER_RE, Policy, as_params

LABELS = {
    "target_position_pct": "new-position size (% of equity)", "hard_cap_pct": "position cap (% of equity)",
    "trim_trigger_pct": "trim trigger (% of equity)", "cash_floor_pct": "cash floor (% of equity)",
    "max_holding_sessions": "maximum holding period (trading days)", "max_open_positions": "maximum open positions",
    "max_new_buys_per_day": "maximum new buys per day", "max_sector_pct": "sector limit (% of equity)",
    "risk_per_trade_pct": "risk per trade (% of equity)", "min_price_usd": "minimum share price (USD)",
    "min_adv20_usd": "minimum daily dollar volume (USD)", "min_score": "decision score threshold",
    "daily_loss_stop_pct": "daily loss stop (%)", "drawdown_stop_pct": "drawdown stop (%)",
    "entries_enabled": "new buying", "banned_tickers": "banned tickers", "allowed_tickers": "allowed tickers",
    "banned_sectors": "banned sectors", "allowed_sectors": "allowed sectors", "banned_sources": "banned sources",
    "report_sections": "report sections", "standing_instructions": "standing instructions",
    "report_time_et": "report time (ET)", "source_trust_caps": "source trust caps", "ban_exempt_tickers":
    "tickers kept despite a ban",
}
# Which direction makes the pilot more cautious (for future-dated changes).
LOWER_IS_SAFER = {"target_position_pct", "hard_cap_pct", "trim_trigger_pct", "max_holding_sessions",
                  "max_open_positions", "max_new_buys_per_day", "max_sector_pct", "risk_per_trade_pct",
                  "daily_loss_stop_pct", "drawdown_stop_pct"}
HIGHER_IS_SAFER = {"cash_floor_pct", "min_price_usd", "min_adv20_usd", "min_score"}


@dataclass
class Outcome:
    params: dict[str, Any]
    done: list[str] = field(default_factory=list)
    not_done: list[str] = field(default_factory=list)
    actions: list[Action] = field(default_factory=list)

    def diff(self, base: Policy) -> dict[str, list]:
        old = as_params(base)
        return {k: [old[k], v] for k, v in self.params.items() if old.get(k) != v}


def _fmt(v: Any) -> str:
    if isinstance(v, bool):
        return "allowed" if v else "PAUSED"
    if isinstance(v, (list, tuple)):
        return ", ".join(map(str, v)) or "(none)"
    if isinstance(v, dict):
        return ", ".join(f"{k}={x}" for k, x in v.items()) or "(none)"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _why(e: ValidationError) -> str:
    msgs = []
    for err in e.errors()[:3]:
        loc = ".".join(str(x) for x in err.get("loc", ()))
        msg = err.get("msg", "").replace("Value error, ", "")
        ctx = err.get("ctx") or {}
        bound = next((f"{k.replace('_', ' ')} {v}" for k, v in ctx.items() if k in ("le", "ge", "lt", "gt")), "")
        msgs.append(f"{LABELS.get(loc, loc) + ': ' if loc else ''}{msg}{' (' + bound + ')' if bound else ''}")
    return "; ".join(msgs)


def _new_value(c: FieldChange, cur: dict[str, Any]) -> tuple[str, Any]:
    f = c.field
    if f in NUMBER_FIELDS:
        old = float(cur[f])
        if c.number is None or not math.isfinite(c.number):
            raise ValueError("no number given")
        if c.op == "set":
            v = c.number
        elif c.op == "multiply":
            if c.number <= 0:
                raise ValueError("a multiplier must be positive")
            v = old * c.number
        elif c.op == "add":
            v = old + c.number
        else:  # remove
            v = old - c.number
        if f in INT_FIELDS:
            # Round toward the cautious side: holding/positions/buys down.
            v = math.floor(v + 1e-9)
        else:
            v = round(v, 4)
        return f, v
    if f == "entries_enabled":
        if c.flag is None:
            raise ValueError("no on/off value given")
        return f, bool(c.flag)
    if f in LIST_FIELDS:
        items = [c.text] if f == "standing_instructions" and c.text and not c.items else list(c.items)
        old = list(cur[f] or [])
        if c.op == "set":
            return f, items
        if c.op == "add":
            return f, old + [x for x in items if x not in old]
        if c.op == "remove":
            low = {str(x).strip().upper() for x in items}
            return f, [x for x in old if str(x).strip().upper() not in low]
        raise ValueError("lists can only be set, added to or removed from")
    if f == "report_time_et":
        if not c.text:
            raise ValueError("no time given")
        hh, mm = c.text.strip().split(":")[:2]
        return f, time(int(hh), int(mm)).isoformat(timespec="minutes")
    if f == "source_trust_cap":
        if not c.items or c.number is None:
            raise ValueError("need a source and a value between 0 and 1")
        caps = dict(cur["source_trust_caps"] or {})
        caps[str(c.items[0]).strip().lower()] = float(c.number)
        return "source_trust_caps", caps
    raise ValueError(f"unknown field {f}")


def _safer(field_: str, old: Any, new: Any) -> bool:
    if field_ in LOWER_IS_SAFER:
        return float(new) <= float(old)
    if field_ in HIGHER_IS_SAFER:
        return float(new) >= float(old)
    if field_ == "entries_enabled":
        return new is False or new == old
    if field_ in ("banned_tickers", "banned_sectors", "banned_sources"):
        return set(old) <= set(new)
    if field_ in ("allowed_tickers", "allowed_sectors"):
        return bool(new) and (not old or set(new) <= set(old))
    return False  # anything else with a future date waits


def apply_changes(base: Policy, changes: list[FieldChange], actions: list[Action], *, fresh_text: str,
                  keep_existing: bool = False, held: set[str] | None = None,
                  effective_at: datetime | None = None, now: datetime | None = None) -> Outcome:
    cur = as_params(base)
    out = Outcome(params=dict(cur))
    future = effective_at is not None and now is not None and effective_at > now
    explicit_resume = False
    for c in changes:
        if not appears_in(c.quote, fresh_text):
            out.not_done.append(f'"{c.quote[:80]}": not acted on, because it is not in the new text of this email '
                                f"(quoted or forwarded text is never treated as an instruction).")
            continue
        try:
            f, v = _new_value(c, out.params)
        except (ValueError, TypeError) as e:
            out.not_done.append(f'"{c.quote[:80]}": not understood well enough to act on ({e}).')
            continue
        trial = {**out.params, f: v}
        if f == "hard_cap_pct":  # keep trim < cap and size < trim
            if float(trial["trim_trigger_pct"]) >= v:
                trial["trim_trigger_pct"] = round(v * 0.95, 4)
            if float(trial["target_position_pct"]) >= float(trial["trim_trigger_pct"]):
                trial["target_position_pct"] = round(v * 0.8, 4)
        if future and not _safer(f, out.params[f], v):
            out.not_done.append(f"{LABELS.get(f, f)} -> {_fmt(v)}: you asked for it from {effective_at:%d %b %H:%M} UTC. "
                                "Scheduled changes that loosen a limit are not supported, so nothing was changed. "
                                "Please send it again when it should start.")
            continue
        try:
            Policy.model_validate(trial)
        except ValidationError as e:
            out.not_done.append(f"{LABELS.get(f, f)} -> {_fmt(v)}: refused, {_why(e)}. "
                                f"Kept at {_fmt(out.params[f])}.")
            continue
        for k in trial:
            if trial[k] != out.params[k]:
                out.done.append(f"{LABELS.get(k, k)}: {_fmt(out.params[k])} -> {_fmt(trial[k])}")
        if f == "entries_enabled" and v is True:
            explicit_resume = True
        out.params = trial
    for a in actions:
        if not appears_in(a.quote, fresh_text):
            out.not_done.append(f'"{a.quote[:80]}": not acted on, because it is not in the new text of this email.')
            continue
        if a.kind == "sell_ticker":
            sym = (a.ticker or "").strip().upper().lstrip("$")
            if not TICKER_RE.match(sym):
                out.not_done.append(f'"{a.quote[:80]}": no valid ticker, nothing sold.')
                continue
            if held is not None and sym not in held:
                out.not_done.append(f"Sell {sym}: we hold no {sym} position, so there was nothing to sell.")
                continue
            out.actions.append(Action(kind="sell_ticker", ticker=sym, quote=a.quote))
            out.done.append(f"Sell {sym}: ordered; it is sold at the next moment the market is open.")
        elif a.kind == "sell_all":
            out.actions.append(Action(kind="sell_all", quote=a.quote))
            out.done.append("Sell everything: ordered; all positions are sold at the next moment the market is open.")
            if not explicit_resume and out.params["entries_enabled"]:
                out.params["entries_enabled"] = False
                out.done.append("New buying: allowed -> PAUSED (the cautious reading of 'sell everything'; "
                                "send 'resume buying' to restart).")
    if keep_existing and held:
        newly = [t for t in held if (t in out.params["banned_tickers"] and t not in cur["banned_tickers"])
                 or (out.params["allowed_tickers"] and t not in out.params["allowed_tickers"])]
        if newly:
            ex = sorted(set(out.params["ban_exempt_tickers"]) | set(newly))
            out.params["ban_exempt_tickers"] = ex
            out.done.append(f"Kept existing positions despite the new restriction, as asked: {', '.join(sorted(newly))}")
    try:  # final check of the whole policy
        Policy.model_validate(out.params)
    except ValidationError as e:  # should not happen (each step was checked), but never store an invalid policy
        out.not_done.append(f"The combined change was refused: {_why(e)}. Nothing was changed.")
        out.params, out.done = dict(cur), []
    return out
