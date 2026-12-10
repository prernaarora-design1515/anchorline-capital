"""Process stored inbound mail exactly once, oldest first, so a later change overrides an earlier one.

For each `emails_in` row with `processed_at` empty:
- not authenticated (any sender but the verified squad address) -> classification `not_authorised`,
  logged, listed in the next daily report, never replied to, never read for instructions;
- older than STALE_HOURS when first seen -> `stale`, not acted on (an old instruction must not fire
  days later after an outage), listed in the report;
- authenticated -> interpret, apply, store a new policy version + one-off actions + the reply, all in ONE
  transaction that also claims the row (`processed_at` set only if still empty), so a crash or a second
  worker can never apply it twice. The reply is then delivered by the outbox (exactly once).

If the model is unavailable: keyword actions (pause / resume / sell) are still applied at once; if there
are none, the email is left for the next cycle for up to RETRY_MINUTES, then answered with a request to
resend.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable

from sqlalchemy import select, update
from sqlalchemy.orm import sessionmaker

from anchorline.config import AUTHORISED_SENDER
from anchorline.db.models import EmailIn, EmailOut, PilotAction, PortfolioSnapshot, Trade
from anchorline.email.outbox import deliver, pending_ids
from anchorline.instructions import quoting
from anchorline.instructions.apply import Outcome, apply_changes
from anchorline.instructions.interpret import ask_model, forbidden, keyword_rules
from anchorline.instructions.schema import InstructionOut
from anchorline.log import get_logger
from anchorline.risk.policy import Policy, as_params, current
from anchorline.timeutil import ensure_utc, utcnow

log = get_logger("anchorline.instructions")
STALE_HOURS = 48
RETRY_MINUTES = 60
ACTIVE = ("pending_entry", "open", "exiting", "trimming")


@dataclass
class ProcessReport:
    seen: int = 0
    not_authorised: int = 0
    stale: int = 0
    changes: int = 0
    questions: int = 0
    irrelevant: int = 0
    deferred: int = 0
    replies: dict[str, int] = field(default_factory=dict)
    events: list[str] = field(default_factory=list)


def _held(s) -> set[str]:
    return set(s.scalars(select(Trade.ticker).where(Trade.status.in_(ACTIVE), Trade.dry_run.is_(False))))


def _when(dt: datetime | None) -> str:
    from anchorline.report.render import when

    return when(ensure_utc(dt).isoformat()) if dt else "-"


def _status_lines(s, pol: Policy) -> list[str]:
    snap = s.scalars(select(PortfolioSnapshot).order_by(PortfolioSnapshot.taken_at.desc()).limit(1)).first()
    held = sorted(_held(s))
    lines = ["Current status:",
             f"- New buying: {'allowed' if pol.entries_enabled else 'PAUSED'}",
             f"- Position size {pol.target_position_pct}% (cap {pol.hard_cap_pct}%), cash floor {pol.cash_floor_pct}%, "
             f"hold at most {pol.max_holding_sessions} trading day(s), at most {pol.max_new_buys_per_day} new buys a day",
             f"- Open positions: {', '.join(held) if held else 'none'}"]
    if snap is not None:
        lines.append(f"- Equity ${float(snap.equity):,.2f}, cash ${float(snap.cash):,.2f} "
                     f"(as of {_when(ensure_utc(snap.taken_at))})")
    if pol.banned_tickers or pol.allowed_tickers or pol.banned_sectors or pol.allowed_sectors or pol.banned_sources:
        lines.append(f"- Restrictions: banned {list(pol.banned_tickers) + list(pol.banned_sectors)}, "
                     f"only {list(pol.allowed_tickers) + list(pol.allowed_sectors) or 'any'}, "
                     f"sources banned {list(pol.banned_sources)}")
    if pol.standing_instructions:
        lines.append("- Standing instructions: " + " | ".join(pol.standing_instructions))
    return lines


def render_reply(e: EmailIn, *, kind: str, out: Outcome | None, refused: list[str], unclear: list[str],
                 effective: datetime, version: int | None, pol: Policy, s, note: str | None = None) -> tuple[str, str]:
    subj = e.subject or "(no subject)"
    subject = subj if subj.lower().startswith("re:") else f"Re: {subj}"
    lines = ["Hello,", ""]
    if kind == "condition_change":
        if out and out.done:
            lines.append(f"Changed (policy version {version}, in force from {_when(effective)}):" if version
                         else f"Done (from {_when(effective)}):")
            lines += [f"- {x}" for x in out.done]
        else:
            lines.append("Nothing was changed by this email.")
        not_done = (out.not_done if out else []) + refused + [f"Not understood, so not acted on: {u}" for u in unclear]
        if note:
            not_done.append(note)
        if not_done:
            lines += ["", "Not done:"] + [f"- {x}" for x in not_done]
        lines += ["", "Positions that break a new limit are brought into line at the next moment the market is "
                  "open (sold or trimmed), unless you asked to keep them."]
    else:
        lines.append("Thank you, noted. This email did not change any trading conditions.")
        extra = refused + ([note] if note else [])
        if extra:
            lines += ["", "Not done:"] + [f"- {x}" for x in extra]
    lines += [""] + _status_lines(s, pol)
    lines += ["", "The daily report and the dashboard have the full detail.",
              "", "Anchorline Capital (automated paper-trading pilot; this reply was generated automatically)."]
    return subject, "\n".join(lines)


def _queue_reply(s, e: EmailIn, subject: str, body: str) -> None:
    s.add(EmailOut(dedup_key=f"reply:{e.id}", kind="reply", to_addrs={"to": [AUTHORISED_SENDER]}, subject=subject[:500],
                   body=body, in_reply_to=(e.message_id or "")[:512] or None, status="pending", attempts=0))


def _claim(s, e_id: int, now: datetime, classification: str, outcome: str) -> bool:
    r = s.execute(update(EmailIn).where(EmailIn.id == e_id, EmailIn.processed_at.is_(None))
                  .values(processed_at=now, classification=classification, outcome=outcome[:4000]))
    return r.rowcount == 1


def _parse_future(x: str | None, now: datetime) -> datetime | None:
    if not x:
        return None
    try:
        dt = ensure_utc(datetime.fromisoformat(x.replace("Z", "+00:00")))
    except ValueError:
        return None
    return dt if dt > now + timedelta(minutes=5) else None


def process_one(sf: sessionmaker, e_id: int, *, now: datetime, guard=None, llm=None, rep: ProcessReport) -> None:
    with sf() as s:
        e = s.get(EmailIn, e_id)
        if e is None or e.processed_at is not None:
            return
        got = ensure_utc(e.received_at or e.fetched_at or now)
        if not e.authenticated:
            if _claim(s, e.id, now, "not_authorised", e.outcome or "not authorised: ignored"):
                s.commit()
                rep.not_authorised += 1
                log.info("email_not_authorised", email_in_id=e.id)
            return
        if now - got > timedelta(hours=STALE_HOURS):
            if _claim(s, e.id, now, "stale", f"received {got.isoformat()}, more than {STALE_HOURS} h before it "
                                             "was processed: not acted on"):
                s.commit()
                rep.stale += 1
            return
        subject, body = e.subject or "", e.body_text or ""
        pol, _ = current(s, now=now)
        held = _held(s)

    fresh, quoted = quoting.split(body)
    if quoting.is_forward(subject) and not quoted:
        # A forward with no recognisable marker: the whole body is someone else's text (cautious reading).
        fresh, quoted = "", body
    # Only a brand-new subject is the sender's own words; a "Re:"/"Fwd:" subject repeats an older message.
    own_subject = not (quoting.is_forward(subject) or quoting.is_reply(subject))
    fresh_all = f"{subject}\n{fresh}" if own_subject else fresh
    refused = [msg for _, msg in forbidden(fresh_all)]
    kw_changes, kw_actions = keyword_rules(fresh_all)
    parsed: InstructionOut | None = None
    model_error = None
    if llm is not None and guard is not None:
        parsed, model_error = ask_model(guard, llm, subject, fresh, quoted, pol)
    else:
        model_error = "no model configured"
    note = None
    if parsed is None:
        if not (kw_changes or kw_actions) and now - got < timedelta(minutes=RETRY_MINUTES):
            rep.deferred += 1
            rep.events.append(f"email {e_id}: model unavailable ({model_error}); will retry")
            return
        parsed = InstructionOut(classification="condition_change" if (kw_changes or kw_actions) else
                                "question_or_information")
        note = ("The automatic reader was unavailable, so only simple commands (pause/resume buying, sell) were "
                "acted on. If this email asked for anything else, please send it again.")
    # Safety net: a pause or a sell seen by the fixed rules is applied even if the model missed it.
    changes = list(parsed.changes)
    if not any(c.field == "entries_enabled" for c in changes):
        changes += [c for c in kw_changes if c.flag is False]
    actions = list(parsed.actions)
    for a in kw_actions:
        if not any(x.kind == a.kind and (x.ticker or "").upper() == (a.ticker or "").upper() for x in actions):
            actions.append(a)
    kind = parsed.classification
    if changes or actions:
        kind = "condition_change"
    if not refused:
        refused += [f"Refused: {x[:200]}" for x in parsed.forbidden_requests]
    effective = _parse_future(parsed.effective_at_utc, now)
    out = apply_changes(pol, changes, actions, fresh_text=fresh_all, keep_existing=parsed.keep_existing_positions,
                        held=held, effective_at=effective, now=now) if kind == "condition_change" else None

    with sf() as s:
        e = s.get(EmailIn, e_id)
        summary = (f"{kind}: done={len(out.done) if out else 0} not_done={len(out.not_done) if out else 0} "
                   f"refused={len(refused)} unclear={len(parsed.unclear)}")
        if not _claim(s, e_id, now, kind, summary):
            s.rollback()
            return  # someone else processed it
        version = None
        if kind == "irrelevant" and not refused:
            s.commit()
            rep.irrelevant += 1
            return
        if out is not None:
            diff = out.diff(pol)
            if diff:
                from anchorline.db.models import PolicyVersion

                last = s.scalars(select(PolicyVersion).order_by(PolicyVersion.version.desc()).limit(1)).first()
                row = PolicyVersion(version=(last.version if last else 0) + 1, origin="email", params=out.params,
                                    diff=diff, note=f"email {e_id}: {(e.subject or '')[:200]}", email_in_id=e_id,
                                    effective_from=now)
                s.add(row)
                version = row.version
            for a in out.actions:
                s.add(PilotAction(kind=a.kind, ticker=a.ticker, email_in_id=e_id, created_at=now, note=a.quote[:300]))
        new_pol = Policy.model_validate(out.params) if out is not None else pol
        subject, body = render_reply(e, kind=kind, out=out, refused=refused, unclear=list(parsed.unclear),
                                     effective=now, version=version, pol=new_pol, s=s, note=note)
        _queue_reply(s, e, subject, body)
        s.commit()
    if kind == "condition_change":
        rep.changes += 1
    else:
        rep.questions += 1
    rep.events.append(f"email {e_id}: {summary}" + (f", policy v{version}" if version else ""))
    log.info("instruction_processed", email_in_id=e_id, kind=kind, policy_version=version,
             done=len(out.done) if out else 0, not_done=len(out.not_done) if out else 0, refused=len(refused))


def process_inbox(sf: sessionmaker, settings, *, guard=None, llm=None, now: datetime | None = None,
                  send: Callable | None = None, already_sent: Callable | None = None) -> ProcessReport:
    now = ensure_utc(now or utcnow())
    rep = ProcessReport()
    with sf() as s:
        ids = list(s.scalars(select(EmailIn.id).where(EmailIn.processed_at.is_(None))
                             .order_by(EmailIn.received_at, EmailIn.id)))
    for i in ids:
        rep.seen += 1
        try:
            process_one(sf, i, now=now, guard=guard, llm=llm, rep=rep)
        except Exception as ex:  # noqa: BLE001 - one bad email must not block the others
            rep.events.append(f"email {i}: error {type(ex).__name__}: {str(ex)[:200]}")
            log.error("instruction_error", email_in_id=i, error=str(ex)[:500])
    for eo_id in pending_ids(sf, ("reply",)):
        r = deliver(sf, settings, eo_id, now=now, send=send, already_sent=already_sent)
        rep.replies[r] = rep.replies.get(r, 0) + 1
    return rep


def policy_history(sf: sessionmaker) -> list[dict]:
    from anchorline.db.models import PolicyVersion

    with sf() as s:
        return [{"version": r.version, "origin": r.origin, "effective_from": r.effective_from, "diff": r.diff,
                 "email_in_id": r.email_in_id, "note": r.note}
                for r in s.scalars(select(PolicyVersion).order_by(PolicyVersion.version))]


__all__ = ["process_inbox", "ProcessReport", "policy_history", "as_params"]
