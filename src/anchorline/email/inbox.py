"""Inbound mail sync: store every received message exactly once, with its sender-authentication verdict.

This is the storage layer only. Reading instructions from mail (classification, policy changes,
replies) is M6. Nothing here acts on message content.

Exactly-once: keyed on the RFC 5322 Message-ID (falls back to Resend's id). Each message is
committed on its own, so a crash mid-sync loses nothing and the next run resumes where it stopped.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from email.utils import getaddresses
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from anchorline.config import AUTHORISED_SENDER
from anchorline.db.models import EmailIn
from anchorline.email.resend_client import MailLike, get_received, list_received
from anchorline.log import get_logger
from anchorline.news.timeparse import parse_timestamp

log = get_logger("anchorline.inbox")
MAX_PAGES = 5
BODY_CHARS = 100_000


def sender_check(msg: dict[str, Any]) -> tuple[bool, str]:
    """The ONLY test for 'this mail may change pilot conditions' (docs/ASSUMPTIONS.md #16).

    All must hold: exactly one From address, equal to the authorised sender; Resend's
    authentication present; dkim == pass; spf != fail. DMARC is recorded, not required, because the
    squad domain publishes p=none, which Resend reports as 'gray' even for genuine mail.
    Do not loosen this to make a test pass.
    """
    addrs = [a.lower().strip() for _, a in getaddresses([str(msg.get("from") or "")]) if a]
    if len(addrs) != 1:
        return False, "from_not_single_address"
    if addrs[0] != AUTHORISED_SENDER:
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


def sync_inbox(sf: sessionmaker, settings: MailLike, *, http: httpx.Client | None = None) -> SyncReport:
    rep = SyncReport()
    after = None
    for _ in range(MAX_PAGES):
        page = list_received(settings, limit=50, after=after, http=http)
        data = page.get("data") or []
        for item in data:
            rep.listed += 1
            key = (item.get("message_id") or f"resend:{item.get('id')}")[:512]
            with sf() as s:
                if s.scalar(select(EmailIn.id).where(EmailIn.message_id == key)) is not None:
                    rep.duplicate += 1
                    continue
                try:
                    full = get_received(settings, item["id"], http=http)
                except Exception as e:  # noqa: BLE001 - leave it unstored; the next sync retries it
                    rep.errors.append(f"{item.get('id')}: {type(e).__name__}")
                    continue
                ok, reason = sender_check(full)
                s.add(EmailIn(
                    message_id=key,
                    received_at=parse_timestamp(str(full.get("created_at") or "").replace(" ", "T")),
                    from_addr=str(full.get("from") or "")[:320],
                    subject=full.get("subject"),
                    auth_results=json.dumps({"resend_id": full.get("id"), "authentication": full.get("authentication"),
                                             "check": reason}),
                    authenticated=ok,
                    body_text=(full.get("text") or "")[:BODY_CHARS] or None,
                    outcome="stored; instruction handling is M6",
                ))
                s.commit()
                rep.new += 1
                rep.authenticated += int(ok)
                log.info("email_in_stored", resend_id=full.get("id"), authenticated=ok, check=reason)
        if not page.get("has_more") or not data:
            break
        after = data[-1].get("id")
    return rep
