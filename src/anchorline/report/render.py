"""Render a report as plain text from frozen facts. Every number printed here comes from `facts`.

The only free-text part is the short summary paragraph at the top, which is either the LLM's wording
(checked: it may only use numbers that appear in the facts) or the template below.
"""

from __future__ import annotations

from datetime import datetime

from anchorline.timeutil import ET, IST, ensure_utc

RULE = "-" * 64


def money(v: float | None) -> str:
    return "n/a" if v is None else (f"-${abs(v):,.2f}" if v < 0 else f"${v:,.2f}")


def pct(v: float | None, signed: bool = True) -> str:
    return "n/a" if v is None else (f"{v:+.2f}%" if signed else f"{v:.2f}%")


def when(iso: str | None) -> str:
    if not iso:
        return "n/a"
    u = ensure_utc(datetime.fromisoformat(iso))
    return f"{u.astimezone(IST):%d %b %H:%M} IST / {u.astimezone(ET):%d %b %H:%M} ET"


def subject(f: dict) -> str:
    a = f.get("account") or {}
    head = "Final wrap-up" if f["kind"] == "wrapup" else "Daily report"
    eq = f" | equity {money(a.get('equity'))} ({pct(a.get('return_pct'))})" if a else ""
    acts = f" | {len(f['bought'])} bought, {len(f['sold'])} sold" if (f["bought"] or f["sold"]) else " | no trades"
    return f"Anchorline {head} {f['report_date']}{eq}{acts}"


def quiet_reason(f: dict) -> str:
    """Why nothing was bought, from stored records only (decision reasons, job skips, executor counts)."""
    d, act = f["decisions"], f.get("activity") or {}
    if d["total"]:
        top = ", ".join(f"{k} ({v})" for k, v in list(d["by_reason"].items())[:3])
        return f"{d['total']} candidate(s) were considered and none passed: {top}."
    if act.get("skipped_jobs"):
        return "The decision step did not run: " + "; ".join(act["skipped_jobs"]) + "."
    if not act.get("signal_job_runs") and not act.get("signal_runs"):
        return (f"The decision step did not run in this period ({f['news']['items_in_window']} news item(s) were stored); "
                "check that the worker was running.")
    return (f"The decision step ran {act.get('signal_runs', 0)} time(s) but no news item became a candidate "
            f"({f['news']['items_in_window']} news item(s) read).")


def template_summary(f: dict) -> str:
    a, tr, d = f.get("account") or {}, f["track_record"], f["decisions"]
    parts = []
    if f["bought"] or f["sold"]:
        parts.append(f"Since the last report the system bought {len(f['bought'])} and sold {len(f['sold'])} position(s).")
    else:
        parts.append("No trades since the last report. " + quiet_reason(f))
    if a:
        parts.append(f"Equity is {money(a.get('equity'))} ({pct(a.get('return_pct'))} since start), "
                     f"cash {money(a.get('cash'))}.")
    parts.append(f"Completed trades so far: {tr['completed']} of the {tr['target']} target, "
                 f"{tr['open_now']} open now.")
    if f["problems"]:
        parts.append(f"{len(f['problems'])} problem(s) need attention (listed at the end).")
    return " ".join(parts)


def render(f: dict, summary: str, summary_source: str) -> str:
    L: list[str] = []
    a = f.get("account")
    title = f"FINAL WRAP-UP (pilot ends {f['final_day']})" if f["kind"] == "wrapup" else "DAILY REPORT"
    L += [f"ANCHORLINE CAPITAL - {title} - {f['report_date']}",
          f"Covers {when(f['window_start'])}  to  {when(f['window_end'])}  (IST / US Eastern)",
          "Paper trading account only. Figures come from the database and the Alpaca paper account.", "",
          summary, f"(summary written by {'the model, numbers checked against the data' if summary_source == 'llm' else 'a fixed template'})",
          ""]

    L += [RULE, "ACCOUNT"]
    if a:
        L += [f"  Equity {money(a['equity'])}   Cash {money(a['cash'])} ({pct(a.get('cash_pct'), False)} of equity)",
              f"  Return since start ({money(a['starting_equity'])}): {pct(a['return_pct'])}",
              f"  Source: {a['source']}"]
    else:
        L.append("  Not available (no broker connection and no snapshot yet).")

    L += ["", RULE, f"BOUGHT since last report ({len(f['bought'])})"]
    for t in f["bought"]:
        L += [f"  {t['ticker']}: {t['entry_qty'] or 0:g} sh @ {money(t['entry_price'])} on {when(t['entered_at'])}",
              f"    Why: {t['thesis']}",
              f"    News: {t['headline']} ({t['source']}, published {when(t['published_at'])})",
              f"    Link: {t['url']}",
              f"    Planned exit: {t['planned_exit_date']} (hard deadline {t['exit_deadline']}); "
              f"stop {money(t['stop_price'])}, target {money(t['take_profit_price'])}"]
    if not f["bought"]:
        d = f["decisions"]
        act = f.get("activity") or {}
        L.append(f"  Nothing bought. {quiet_reason(f)}")
        L.append(f"  Activity: {f['news']['items_in_window']} news item(s) stored, {act.get('signal_runs', 0)} decision run(s)"
                 f" ({act.get('signal_runs_failed', 0)} failed), {d['total']} candidate(s), {d['proposed']} proposed, "
                 f"{d['skipped_or_rejected']} skipped or rejected.")
        for k, v in (act.get("execute_counts") or {}).items():
            L.append(f"    executor: {v} x {k}")
        for code, n in d["by_reason"].items():
            L.append(f"    {n} x {code}")
        for ex in d["examples"]:
            L.append(f"    e.g. {ex['ticker']} (decision {ex['decision_id']}): {ex['reason']}")

    L += ["", RULE, f"SOLD since last report ({len(f['sold'])})"]
    for t in f["sold"]:
        L += [f"  {t['ticker']}: {t['exit_qty'] or 0:g} sh, bought {money(t['entry_price'])}, sold {money(t['exit_price'])}"
              f" -> {money(t['realized_pnl'])} ({pct(t['return_pct'])}), reason: {t['exit_reason']}",
              f"    Original news: {t['headline']} - {t['url']}"]
    if not f["sold"]:
        L.append("  Nothing sold.")

    show = set(f.get("report_sections") or ()) or None  # None = every optional section (squad can trim, M6)

    def want(name: str) -> bool:
        return show is None or name in show

    tr = f["track_record"]
    if want("track_record"):
        L += ["", RULE, "HOW TRADES HAVE TURNED OUT (all completed trades)",
          f"  {tr['completed']} completed of {tr['target']} target: {tr['wins']} won, {tr['losses']} lost, "
          f"realised {money(tr['realized_pnl'])}, average {pct(tr['avg_return_pct'])} per trade",
          f"  Exit reasons: {', '.join(f'{k} {v}' for k, v in tr['exit_reasons'].items()) or 'none yet'}"]
        for g in f.get("by_event") or []:
            L.append(f"  {g['event_type']}: {g['trades']} trade(s), {g['right']} right / {g['wrong']} wrong vs SPY, "
                     f"average {pct(g['avg_return'])} ({pct(g['avg_excess'])} vs SPY)")

    if want("open_positions"):
        L += ["", RULE, f"OPEN POSITIONS ({len(f['open'])})"]
    for t in (f["open"] if want("open_positions") else []):
        L.append(f"  {t['ticker']}: {t['current_qty'] or t['entry_qty'] or 0:g} sh, entry {money(t['entry_price'])}, "
                 f"now {money(t.get('current_price'))} ({pct(t.get('unrealized_pct'))}, {money(t.get('unrealized_pnl'))}); "
                 f"exit planned {t['planned_exit_date']}, deadline {t['exit_deadline']}")
    if not f["open"] and want("open_positions"):
        L.append("  None.")

    if want("source_trust"):
        L += ["", RULE, "SOURCE TRUST"]
    for x in (f["sources"] if want("source_trust") else []):
        ch = "" if x["change"] is None or abs(x["change"]) < 1e-9 else f" (changed {x['change']:+.3f})"
        L.append(f"  {x['name']}: {x['trust']:.3f}{ch}" + (f" - {x['reason']}" if x.get("reason") and ch else ""))

    p = f["policy"]
    P: list[str] = []
    P += ["", RULE, f"POLICY IN FORCE: version {p['version']} ({p['origin']}, from {when(p['effective_from'])})",
          f"  New entries {'allowed' if p['entries_enabled'] else 'PAUSED'}; all positions closed by {p['final_day']}"]
    for k, v in p["changed_from_default"].items():
        P.append(f"  {k}: {v['now']} (default {v['default']})")
    for v in p["new_in_window"]:
        P.append(f"  New since last report: version {v['version']} from {v['origin']}" + (f" - {v['note']}" if v["note"] else ""))
    if not p["changed_from_default"] and not p["new_in_window"]:
        P.append("  Defaults, no changes.")
    if want("policy"):
        L += P

    m = f.get("mail") or {}
    if m.get("instructions") or m.get("not_authorised"):
        L += ["", RULE, "EMAIL"]
        for x in m.get("instructions") or []:
            L.append(f"  From the squad, {when(x['received_at'])}: \"{x['subject']}\" -> {x['outcome']}")
        for x in m.get("not_authorised") or []:
            L.append(f"  NOT AUTHORISED, ignored: {x['sender']}, {when(x['received_at'])}"
                     + (f", \"{x['subject']}\"" if x.get("subject") else ""))

    c = f["cost"]
    C = ["", RULE, "RUNNING COST",
          f"  Actual spend: {money(c['actual_spend_usd'])} (Gemini free tier, no billing)",
          f"  Model calls: {c['window']['calls']} since last report, {c['total']['calls']} in total "
          f"(paid-tier equivalent {money(c['total']['paid_tier_equivalent_usd'])})"]
    q = f.get("quota") or {}
    if q.get("entries_paused"):
        C.append("  Free-tier limit reached: new entries paused until the quota reset; exits and stops unaffected.")
    elif q.get("blocks"):
        C.append("  Short rate-limit pauses: " + ", ".join(f"{k} {v}" for k, v in q["blocks"].items()) + ".")
    else:
        C.append("  Within the free-tier limits.")
    if want("cost"):
        L += C

    u = f.get("uptime")
    if u is not None:
        L += ["", RULE, "WORKER UPTIME",
              f"  {u['ticks']} tick(s) since last report ({', '.join(f'{k} {v}' for k, v in u['runners'].items()) or 'none'})"]
        if not u["market_hours_checked"]:
            L.append("  Market-hours check unavailable (no calendar); see the dashboard.")
        elif u["gaps"]:
            for g in u["gaps"]:
                L.append(f"  STALE: no tick for {g['minutes']} min during US market hours, {when(g['from'])} to {when(g['to'])}"
                         + (" (still stale)" if g.get("ongoing") else ""))
        else:
            L.append(f"  No gap over {u['threshold_min']} min while the US market was open.")

    L += ["", RULE, f"PROBLEMS ({len(f['problems'])})"]
    for x in f["problems"]:
        L.append(f"  - {x['what']}: {x['detail']}")
    if not f["problems"]:
        L.append("  None.")
    if f.get("previous_report") is None:
        L.append("  (First report: covers everything since the system started.)")

    L += ["", "This report is sent automatically. Replies from the authorised squad address can change pilot",
          "conditions; no email can switch to a live account, reveal secrets or add recipients."]
    return "\n".join(L) + "\n"
