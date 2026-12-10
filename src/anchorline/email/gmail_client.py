"""Gmail transport ($0): SMTP to send, IMAP to read, with an app password.

Facts used (checked 2026-12-09, see docs/DECISIONS.md):
- Gmail app passwords still work for IMAP/SMTP; they need 2-Step Verification
  (support.google.com/accounts/answer/185833; knowledge.workspace.google.com ... less-secure-apps).
- smtp.gmail.com 587 STARTTLS, imap.gmail.com 993 SSL.
- Gmail shows an `Authentication-Results` header with spf/dkim/dmarc on received mail
  (support.google.com/mail/answer/180707).

Sender authentication: we trust ONLY the topmost Authentication-Results header, and only if its
authserv-id is mx.google.com. Gmail's receiving server adds it on arrival, above anything the sender
wrote, so a forged header inside the message sits lower and is ignored. DKIM counts as "pass" only
when a passing signature's domain equals the From domain (alignment); otherwise it is reported as
"unaligned". That gives the same {spf, dkim, dmarc} shape that `inbox.sender_check` already uses.
"""

from __future__ import annotations

import hashlib
import imaplib
import re
import smtplib
import ssl
from datetime import timedelta
from email import message_from_bytes, policy
from email.message import EmailMessage, Message
from email.utils import format_datetime, getaddresses, parsedate_to_datetime
from typing import Any, Callable

from anchorline.log import get_logger
from anchorline.net import call_with_retry
from anchorline.timeutil import utcnow

log = get_logger("anchorline.gmail")
TRUSTED_AUTHSERV = "mx.google.com"

SmtpFactory = Callable[[Any], Any]
ImapFactory = Callable[[Any], Any]


def message_id_for(key: str, mail_address: str) -> str:
    """Deterministic Message-ID, so a retried send is recognisable as the same email."""
    domain = mail_address.rsplit("@", 1)[-1]
    return f"<anchorline-{hashlib.sha256(key.encode()).hexdigest()[:32]}@{domain}>"


def _smtp(settings) -> smtplib.SMTP:
    c = smtplib.SMTP(settings.gmail_smtp_host, settings.gmail_smtp_port, timeout=settings.http_timeout_seconds)
    c.starttls(context=ssl.create_default_context())
    c.login(settings.mail_address, settings.gmail_app_password.get_secret_value())
    return c


def _imap(settings) -> imaplib.IMAP4_SSL:
    c = imaplib.IMAP4_SSL(settings.gmail_imap_host, settings.gmail_imap_port,
                          ssl_context=ssl.create_default_context(), timeout=settings.http_timeout_seconds)
    c.login(settings.mail_address, settings.gmail_app_password.get_secret_value())
    return c


def send_email(settings, to: list[str], subject: str, text: str, *, idempotency_key: str | None = None,
               in_reply_to: str | None = None, smtp_factory: SmtpFactory | None = None) -> str:
    """Send a plain-text email. Returns the Message-ID. Exactly-once is enforced by `emails_out`."""
    msg = EmailMessage()
    msg["From"] = settings.mail_address
    msg["To"] = ", ".join(to)
    msg["Subject"] = subject
    msg["Date"] = format_datetime(utcnow())
    msg["Message-ID"] = message_id_for(idempotency_key or f"{subject}|{utcnow().isoformat()}", settings.mail_address)
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = in_reply_to
    msg.set_content(text)

    def go() -> str:
        c = (smtp_factory or _smtp)(settings)
        try:
            c.send_message(msg)
        finally:
            try:
                c.quit()
            except Exception:  # noqa: BLE001
                pass
        return msg["Message-ID"]

    mid = call_with_retry("gmail.smtp.send", go, attempts=settings.http_retry_attempts)
    log.info("email_sent", transport="gmail", to_count=len(to), message_id=mid)
    return mid


def _sent_folder(c) -> str:
    """The mailbox flagged \\Sent (its name depends on the account language), else Gmail's English name."""
    typ, rows = c.list()
    for raw in rows or []:
        line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
        if "\\Sent" in line:
            name = line.rsplit(' "/" ', 1)[-1].strip()
            return name if name.startswith('"') else f'"{name}"'
    return '"[Gmail]/Sent Mail"'


def sent_contains(settings, key: str, *, imap_factory: ImapFactory | None = None) -> bool:
    """Was the email with this idempotency key already sent? Looks up its fixed Message-ID in Sent.

    Used before re-sending a report whose earlier attempt may have reached Gmail just before a crash.
    Raises on IMAP errors: the caller must then NOT resend (it retries later instead).
    """
    mid = message_id_for(key, settings.mail_address)

    def go() -> bool:
        c = (imap_factory or _imap)(settings)
        try:
            folder = _sent_folder(c)
            typ, _ = c.select(folder, readonly=True)
            if typ != "OK":
                raise RuntimeError(f"cannot open sent folder {folder}")
            typ, data = c.search(None, "HEADER", "Message-ID", mid)
            if typ != "OK":
                raise RuntimeError("IMAP search failed")
            return bool(data and data[0] and data[0].split())
        finally:
            try:
                c.logout()
            except Exception:  # noqa: BLE001
                pass

    return call_with_retry("gmail.imap.sent_check", go, attempts=settings.http_retry_attempts)


# ------------------------------------------------------------------ authentication
_RESULT_RE = re.compile(r"\b(spf|dkim|dmarc)\s*=\s*([a-z_]+)([^;]*)", re.I)
_PROP_RE = re.compile(r"\bheader\.(?:i|d)\s*=\s*@?([^\s;]+)", re.I)
_QUOTED_RE = re.compile(r'"(?:[^"\\]|\\.)*"')
_COMMENT_RE = re.compile(r"\([^()]*\)")


def _strip_untrusted(text: str) -> str:
    """Drop quoted strings and comments: they can echo sender-controlled text (e.g. a quoted local part in
    smtp.mailfrom, or the envelope address in the SPF comment), which must never be read as a verdict."""
    text = _QUOTED_RE.sub('""', text)
    while True:
        new = _COMMENT_RE.sub(" ", text)
        if new == text:
            return text
        text = new


def authentication_from_headers(msg: Message) -> dict[str, Any] | None:
    """Verdicts from Gmail's own (topmost) Authentication-Results header, or None if untrusted/missing."""
    headers = msg.get_all("Authentication-Results") or []
    if not headers:
        return None
    top = " ".join(str(headers[0]).split())
    authserv = top.split(";", 1)[0].strip().lower()
    if authserv != TRUSTED_AUTHSERV:
        return None
    froms = [a.lower() for _, a in getaddresses([str(msg.get("From") or "")]) if a]
    from_domain = froms[0].rsplit("@", 1)[-1] if len(froms) == 1 else None

    out: dict[str, Any] = {"spf": "none", "dkim": "none", "dmarc": "none", "dkim_domains": [], "authserv": authserv}
    dkim_seen: list[tuple[str, str | None]] = []
    body = _strip_untrusted(top.split(";", 1)[1]) if ";" in top else ""
    for kind, verdict, rest in _RESULT_RE.findall(body):
        kind, verdict = kind.lower(), verdict.lower()
        if kind == "dkim":
            m = _PROP_RE.search(rest)
            dom = m.group(1).lower().rsplit("@", 1)[-1].rstrip(".") if m else None
            dkim_seen.append((verdict, dom))
        elif out[kind] == "none":
            out[kind] = verdict
    out["dkim_domains"] = [d for _, d in dkim_seen if d]
    if any(v == "pass" and d and from_domain and d == from_domain for v, d in dkim_seen):
        out["dkim"] = "pass"
    elif any(v == "pass" for v, _ in dkim_seen):
        out["dkim"] = "unaligned"
    elif dkim_seen:
        out["dkim"] = dkim_seen[0][0]
    return out


def text_body(msg: Message) -> str:
    if msg.is_multipart():
        part = msg.get_body(preferencelist=("plain",)) if hasattr(msg, "get_body") else None
        if part is None:
            return ""
        return str(part.get_content())
    try:
        return str(msg.get_content())
    except Exception:  # noqa: BLE001
        return str(msg.get_payload(decode=True) or b"", "utf-8", "replace")


def to_record(raw: bytes) -> dict[str, Any]:
    """Parse one raw RFC 5322 message into the dict shape `inbox` stores."""
    msg = message_from_bytes(raw, policy=policy.default)
    try:
        received = parsedate_to_datetime(str(msg.get("Date"))) if msg.get("Date") else None
    except (TypeError, ValueError):
        received = None
    return {
        "message_id": str(msg.get("Message-ID") or "").strip() or None,
        "from": str(msg.get("From") or ""),
        "subject": str(msg.get("Subject") or ""),
        "received_at": received,
        "text": text_body(msg),
        "authentication": authentication_from_headers(msg),
        "header_names": sorted({k for k in msg.keys()}),
    }


# ------------------------------------------------------------------ reading
def fetch_recent(settings, *, known: Callable[[str], bool], imap_factory: ImapFactory | None = None) -> tuple[list[dict], int, list[str]]:
    """Read INBOX for the last `gmail_sync_days` days without marking anything read.

    Two passes: Message-IDs first (cheap), then full bodies only for messages not stored yet.
    Returns (new records, number of messages listed, errors).
    """
    since = (utcnow() - timedelta(days=settings.gmail_sync_days)).strftime("%d-%b-%Y")

    def go():
        records: list[dict] = []
        errors: list[str] = []
        c = (imap_factory or _imap)(settings)
        try:
            c.select("INBOX", readonly=True)
            typ, data = c.uid("SEARCH", None, "SINCE", since)
            uids = (data[0] or b"").split() if typ == "OK" else []
            listed = 0
            for uid in uids:
                listed += 1
                typ, hd = c.uid("FETCH", uid, "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])")
                hdr = next((part[1] for part in hd if isinstance(part, tuple)), b"") if typ == "OK" else b""
                mid = str(message_from_bytes(hdr, policy=policy.default).get("Message-ID") or "").strip()
                key = mid or f"gmail-uid:{uid.decode()}"
                if known(key):
                    records.append({"_duplicate": True, "message_id": key})
                    continue
                typ, full = c.uid("FETCH", uid, "(BODY.PEEK[])")
                raw = next((part[1] for part in full if isinstance(part, tuple)), None) if typ == "OK" else None
                if not raw:
                    errors.append(f"uid {uid.decode()}: fetch failed")  # left unstored; next sync retries
                    continue
                rec = to_record(raw)
                rec["message_id"] = rec["message_id"] or key
                records.append(rec)
            return records, listed, errors
        finally:
            try:
                c.logout()
            except Exception:  # noqa: BLE001
                pass

    return call_with_retry("gmail.imap.fetch", go, attempts=settings.http_retry_attempts)


def find_by_subject(settings, subject: str, *, wait_seconds: float = 60, poll_seconds: float = 5,
                    imap_factory: ImapFactory | None = None, sleep: Callable[[float], None] | None = None) -> dict | None:
    """Poll INBOX for a message with this exact subject (doctor / mail-check probe)."""
    import time

    sleep = sleep or time.sleep
    deadline = time.monotonic() + wait_seconds
    while True:
        recs, _, _ = fetch_recent(settings, known=lambda _k: False, imap_factory=imap_factory)
        for r in recs:
            if r.get("subject") == subject:
                return r
        if time.monotonic() >= deadline:
            return None
        sleep(poll_seconds)
