"""Inbound mail sync: record every received message exactly once, with its sender-authentication verdict.

Privacy (the system address may be a personal inbox): only mail whose From is the authorised squad
address is stored in full (subject and text), whether or not it passes authentication, so spoofing
attempts stay auditable. Every other message is recorded as metadata only: time, the sender's domain
(the full address only for the squad's own domain), and "ignored". No subject, no text.

This is the storage layer only. Reading instructions from mail (classification, policy changes,
replies) is M6. Nothing here acts on message content.

Exactly-once: keyed on the RFC 5322 Message-ID (falls back to the transport's own id). Each message
is committed on its own, so a crash mid-sync loses nothing and the next run resumes where it stopped.
Works with both transports: Gmail IMAP (default, $0) and Resend Receiving.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from email.utils import getaddresses
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from anchorline.config import AUTHORISED_SENDER, is_authorised_address
from anchorline.db.models import EmailIn
from anchorline.email.resend_client import MailLike, get_received, list_received
from anchorline.log import get_logger
from anchorline.news.timeparse import parse_timestamp

log = get_logger("anchorline.inbox")
MAX_PAGES = 5
BODY_CHARS = 100_000


def sender_check(msg: dict[str, Any]) -> tuple[bool, str]:
    """The ONLY test for 'this mail may change pilot conditions' (docs/ASSUMPTIONS.md #16).

    All must hold: exactly one From address, equal to the authorised sender (or its own +tag); authentication verdicts
    present from a trusted receiving server (Resend's, or Gmail's topmost mx.google.com
    Authentication-Results); dkim == pass with the signing domain equal to the From domain; spf != fail.
    DMARC is recorded, not required: the squad domain publishes p=none (see docs/ASSUMPTIONS.md #16).
    Do not loosen this to make a test pass.
    """
    addrs = [a.lower().strip() for _, a in getaddresses([str(msg.get("from") or "")]) if a]
    if len(addrs) != 1:
        return False, "from_not_single_address"
    if not is_authorised_address(addrs[0]):
        return False, "sender_not_authorised"
    auth = msg.get("authentication")
    if not isinstance(auth, dict):
        return False, "no_authentication_results"
    if auth.get("dkim") != "pass":
        return False, f"dkim_{auth.get('dkim') or 'missing'}"
    if auth.get("spf") == "fail":
        return False, "spf_fail"
    return True, "authenticated"


@dataclass
class SyncReport:
    listed: int = 0
    new: int = 0
    duplicate: int = 0
    authenticated: int = 0
    errors: list[str] = field(default_factory=list)


SQUAD_DOMAIN = AUTHORISED_SENDER.rsplit("@", 1)[1]


def _from_address(from_addr: str) -> str:
    addrs = [a.lower().strip() for _, a in getaddresses([str(from_addr or "")]) if a]
    return addrs[0] if len(addrs) == 1 else ""


def keep_in_full(from_addr: str) -> bool:
    """Only mail claiming to be from the authorised sender is stored with subject and text."""
    return is_authorised_address(_from_address(from_addr))


def redacted_sender(from_addr: str) -> str:
    addr = _from_address(from_addr)
    if not addr or "@" not in addr:
        return "(unparseable sender)"
    domain = addr.rsplit("@", 1)[1]
    return addr if domain == SQUAD_DOMAIN else f"*@{domain}"


def _store(sf: sessionmaker, rep: SyncReport, *, key: str, received_at, from_addr: str, subject, text,
           authentication, transport_id: str | None) -> None:
    ok, reason = sender_check({"from": from_addr, "authentication": authentication})
    full = keep_in_full(from_addr)
    if not full:  # someone else's mail in this inbox: metadata only
        from_addr, subject, text = redacted_sender(from_addr), None, None
        authentication, transport_id = None, None
    with sf() as s:
        if s.scalar(select(EmailIn.id).where(EmailIn.message_id == key)) is not None:
            rep.duplicate += 1
            return
        s.add(EmailIn(
            message_id=key,
            received_at=received_at,
            from_addr=(from_addr or "")[:320],
            subject=subject,
            auth_results=json.dumps({"transport_id": transport_id, "authentication": authentication, "check": reason},
                                    default=str),
            authenticated=ok,
            body_text=(text or "")[:BODY_CHARS] or None,
            outcome=("stored; instruction handling is M6" if full
                     else f"ignored: {reason}; subject and text not stored (privacy)"),
        ))
        s.commit()
    rep.new += 1
    rep.authenticated += int(ok)
    log.info("email_in_stored", transport_id=transport_id, authenticated=ok, check=reason)


def _known(sf: sessionmaker, key: str) -> bool:
    with sf() as s:
        return s.scalar(select(EmailIn.id).where(EmailIn.message_id == key[:512])) is not None


def sync_inbox(sf: sessionmaker, settings: MailLike, *, http: httpx.Client | None = None,
               imap_factory=None) -> SyncReport:
    if getattr(settings, "mail_transport", "resend") == "gmail":
        return _sync_gmail(sf, settings, imap_factory)
    return _sync_resend(sf, settings, http)


def _sync_gmail(sf: sessionmaker, settings, imap_factory) -> SyncReport:
    from anchorline.email.gmail_client import fetch_recent

    rep = SyncReport()
    records, listed, errors = fetch_recent(settings, known=lambda k: _known(sf, k), imap_factory=imap_factory)
    rep.listed, rep.errors = listed, list(errors)
    for r in records:
        if r.get("_duplicate"):
            rep.duplicate += 1
            continue
        _store(sf, rep, key=r["message_id"][:512], received_at=r.get("received_at"), from_addr=r.get("from") or "",
               subject=r.get("subject"), text=r.get("text"), authentication=r.get("authentication"),
               transport_id=r["message_id"])
    return rep


def _sync_resend(sf: sessionmaker, settings, http) -> SyncReport:
    rep = SyncReport()
    after = None
    for _ in range(MAX_PAGES):
        page = list_received(settings, limit=50, after=after, http=http)
        data = page.get("data") or []
        for item in data:
            rep.listed += 1
            key = (item.get("message_id") or f"resend:{item.get('id')}")[:512]
            if _known(sf, key):
                rep.duplicate += 1
                continue
            try:
                full = get_received(settings, item["id"], http=http)
            except Exception as e:  # noqa: BLE001 - leave it unstored; the next sync retries it
                rep.errors.append(f"{item.get('id')}: {type(e).__name__}")
                continue
            _store(sf, rep, key=key,
                   received_at=parse_timestamp(str(full.get("created_at") or "").replace(" ", "T")),
                   from_addr=str(full.get("from") or ""), subject=full.get("subject"), text=full.get("text"),
                   authentication=full.get("authentication"), transport_id=full.get("id"))
        if not page.get("has_more") or not data:
            break
        after = data[-1].get("id")
    return rep
