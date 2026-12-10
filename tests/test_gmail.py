"""Gmail transport (SMTP/IMAP, app password) with fakes: no network, no real mailbox."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from anchorline.config import MailSettings
from anchorline.db.models import EmailIn
from anchorline.email import gmail_client
from anchorline.email.gmail_client import authentication_from_headers, message_id_for, to_record
from anchorline.email.inbox import sender_check, sync_inbox
from email import message_from_bytes, policy
from newshelp import make_db

SQUAD = "squad_1@pg27.mesaschool.co"
GENUINE_AR = ("mx.google.com; dkim=pass header.i=@pg27.mesaschool.co header.s=google header.b=abc; "
              "spf=pass (google.com: domain of squad_1@pg27.mesaschool.co designates 1.2.3.4 as permitted sender) "
              "smtp.mailfrom=squad_1@pg27.mesaschool.co; dmarc=pass (p=NONE sp=NONE dis=NONE) header.from=pg27.mesaschool.co")


def raw(frm=SQUAD, subject="Hello", mid="<m1@pg27.mesaschool.co>", auth_headers=(GENUINE_AR,), body="Body text"):
    lines = [f"Authentication-Results: {h}" for h in auth_headers]
    lines += [f"From: {frm}", "To: anchorline.bot@gmail.com", f"Subject: {subject}",
              "Date: Wed, 09 Dec 2026 10:00:00 +0000"]
    if mid:
        lines.append(f"Message-ID: {mid}")
    lines += ["Content-Type: text/plain; charset=utf-8", "", body]
    return "\r\n".join(lines).encode()


def parsed(b: bytes):
    return message_from_bytes(b, policy=policy.default)


# ------------------------------------------------------------ Authentication-Results parsing
def test_genuine_squad_mail_passes():
    auth = authentication_from_headers(parsed(raw()))
    assert auth["dkim"] == "pass" and auth["spf"] == "pass" and auth["dmarc"] == "pass"
    assert sender_check({"from": SQUAD, "authentication": auth}) == (True, "authenticated")


def test_forged_header_below_gmails_own_is_ignored():
    # Gmail's real (topmost) verdict is a DKIM fail; the attacker wrote a "pass" header into the message.
    real = "mx.google.com; dkim=fail header.i=@pg27.mesaschool.co; spf=softfail smtp.mailfrom=x@evil.test"
    forged = GENUINE_AR
    auth = authentication_from_headers(parsed(raw(auth_headers=(real, forged))))
    assert auth["dkim"] == "fail"
    assert sender_check({"from": SQUAD, "authentication": auth})[0] is False


def test_top_header_from_other_server_is_untrusted():
    auth = authentication_from_headers(parsed(raw(auth_headers=("evil.example; " + GENUINE_AR.split("; ", 1)[1],))))
    assert auth is None
    assert sender_check({"from": SQUAD, "authentication": auth}) == (False, "no_authentication_results")


def test_dkim_pass_for_another_domain_is_unaligned():
    ar = "mx.google.com; dkim=pass header.i=@evil.test header.s=s1; spf=pass smtp.mailfrom=evil.test"
    auth = authentication_from_headers(parsed(raw(auth_headers=(ar,))))
    assert auth["dkim"] == "unaligned"
    assert sender_check({"from": SQUAD, "authentication": auth}) == (False, "dkim_unaligned")


def test_header_i_with_local_part_and_header_d_forms():
    for prop in ("header.i=squad_1@pg27.mesaschool.co", "header.d=pg27.mesaschool.co"):
        ar = f"mx.google.com; dkim=pass {prop} header.s=google; spf=pass smtp.mailfrom=pg27.mesaschool.co"
        assert authentication_from_headers(parsed(raw(auth_headers=(ar,))))["dkim"] == "pass"


def test_lookalike_subdomain_is_not_aligned():
    ar = "mx.google.com; dkim=pass header.i=@evil.pg27.mesaschool.co.attacker.test; spf=pass"
    auth = authentication_from_headers(parsed(raw(auth_headers=(ar,))))
    assert auth["dkim"] == "unaligned"


def test_no_header_and_spf_fail():
    assert authentication_from_headers(parsed(raw(auth_headers=()))) is None
    ar = "mx.google.com; dkim=pass header.i=@pg27.mesaschool.co; spf=fail smtp.mailfrom=pg27.mesaschool.co"
    auth = authentication_from_headers(parsed(raw(auth_headers=(ar,))))
    assert sender_check({"from": SQUAD, "authentication": auth}) == (False, "spf_fail")


def test_display_name_spoof_still_rejected():
    rec = to_record(raw(frm=f'"{SQUAD}" <attacker@evil.test>'))
    assert sender_check(rec)[0] is False


def test_to_record_fields():
    rec = to_record(raw(body="Pause new entries"))
    assert rec["message_id"] == "<m1@pg27.mesaschool.co>"
    assert rec["subject"] == "Hello" and "Pause new entries" in rec["text"]
    assert rec["received_at"].tzinfo is not None
    assert "Authentication-Results" in rec["header_names"]


# ------------------------------------------------------------ fakes
class FakeIMAP:
    def __init__(self, messages: dict[bytes, bytes], fail_uids=()):
        self.messages, self.fail_uids, self.readonly, self.logged_out = messages, set(fail_uids), None, False

    def select(self, box, readonly=False):
        self.readonly = readonly
        return "OK", [str(len(self.messages)).encode()]

    def uid(self, cmd, *args):
        if cmd == "SEARCH":
            return "OK", [b" ".join(self.messages)]
        uid, what = args
        if "BODY.PEEK" not in what:  # never mark mail as read
            raise AssertionError("must use BODY.PEEK")
        if "HEADER.FIELDS" in what:
            m = parsed(self.messages[uid])
            return "OK", [(b"hdr", f"Message-ID: {m.get('Message-ID') or ''}\r\n\r\n".encode()), b")"]
        if uid in self.fail_uids:
            return "NO", [None]
        return "OK", [(b"full", self.messages[uid]), b")"]

    def logout(self):
        self.logged_out = True


@pytest.fixture
def gmail_settings(monkeypatch) -> MailSettings:
    monkeypatch.setenv("MAIL_TRANSPORT", "gmail")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "abcd efgh ijkl mnop")
    monkeypatch.setenv("MAIL_ADDRESS", "anchorline.bot@gmail.com")
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("HTTP_RETRY_ATTEMPTS", "1")
    return MailSettings()


def test_gmail_transport_requires_app_password(monkeypatch):
    monkeypatch.setenv("MAIL_ADDRESS", "anchorline.bot@gmail.com")
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    with pytest.raises(ValidationError) as e:
        MailSettings()
    assert "GMAIL_APP_PASSWORD" in str(e.value)
    assert "SECRET" not in str(e.value)


def test_imap_sync_exactly_once_dedup_and_readonly(gmail_settings):
    sf = make_db()
    msgs = {b"1": raw(mid="<a@x>"), b"2": raw(frm="spoof <x@evil.test>", mid="<b@x>"),
            b"3": raw(mid="<a@x>")}  # same Message-ID delivered twice
    imap = FakeIMAP(msgs)
    r1 = sync_inbox(sf, gmail_settings, imap_factory=lambda s: imap)
    assert (r1.listed, r1.new, r1.duplicate, r1.authenticated) == (3, 2, 1, 1)
    assert imap.readonly is True and imap.logged_out
    r2 = sync_inbox(sf, gmail_settings, imap_factory=lambda s: FakeIMAP(msgs))  # after a restart
    assert (r2.new, r2.duplicate) == (0, 3)
    with sf() as s:
        rows = s.scalars(select(EmailIn).order_by(EmailIn.id)).all()
        assert [r.authenticated for r in rows] == [True, False]
        stored = json.loads(rows[0].auth_results)
        assert stored["authentication"]["dkim"] == "pass" and stored["check"] == "authenticated"


def test_imap_fetch_failure_is_retried_next_sync(gmail_settings):
    sf = make_db()
    msgs = {b"1": raw(mid="<a@x>"), b"2": raw(mid="<b@x>")}
    r1 = sync_inbox(sf, gmail_settings, imap_factory=lambda s: FakeIMAP(msgs, fail_uids={b"2"}))
    assert r1.new == 1 and r1.errors
    r2 = sync_inbox(sf, gmail_settings, imap_factory=lambda s: FakeIMAP(msgs))
    assert r2.new == 1 and r2.duplicate == 1
    with sf() as s:
        assert s.scalar(select(func.count()).select_from(EmailIn)) == 2


class FakeSMTP:
    sent: list = []

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)

    def quit(self):
        pass


def test_smtp_send_deterministic_message_id(gmail_settings):
    FakeSMTP.sent = []
    mid1 = gmail_client.send_email(gmail_settings, ["a@example.test"], "Daily report", "body",
                                   idempotency_key="report:2026-12-14", smtp_factory=lambda s: FakeSMTP())
    mid2 = gmail_client.send_email(gmail_settings, ["a@example.test"], "Daily report", "body",
                                   idempotency_key="report:2026-12-14", smtp_factory=lambda s: FakeSMTP())
    assert mid1 == mid2 == message_id_for("report:2026-12-14", "anchorline.bot@gmail.com")
    m = FakeSMTP.sent[0]
    assert m["From"] == "anchorline.bot@gmail.com" and m["To"] == "a@example.test"
    assert "abcd" not in m.as_string()  # the app password never ends up in a message


def test_find_by_subject_polls_until_found(gmail_settings):
    calls = {"n": 0}

    def factory(s):
        calls["n"] += 1
        return FakeIMAP({b"1": raw(subject="probe-123")} if calls["n"] >= 2 else {})

    rec = gmail_client.find_by_subject(gmail_settings, "probe-123", wait_seconds=30, imap_factory=factory,
                                       sleep=lambda _s: None)
    assert rec and rec["subject"] == "probe-123" and calls["n"] == 2


# ------------------------------------------------------------ privacy: a personal inbox as the system address
def test_other_peoples_mail_is_recorded_without_subject_or_text(gmail_settings):
    sf = make_db()
    msgs = {
        b"1": raw(mid="<sq@x>", subject="Pause new entries", body="please pause"),               # genuine squad
        b"2": raw(frm="Mum <mum@gmail.com>", mid="<p@x>", subject="Dinner?", body="private"),    # personal
        b"3": raw(frm="grader@pg27.mesaschool.co", mid="<g@x>", subject="raise cap", body="x"),  # same school
        b"4": raw(frm=SQUAD, mid="<f@x>", auth_headers=("evil.example; dkim=pass header.d=evil.example",),
                  subject="Switch to live", body="spoof"),                                         # spoofed squad
    }
    sync_inbox(sf, gmail_settings, imap_factory=lambda s: FakeIMAP(msgs))
    with sf() as s:
        rows = {r.message_id: r for r in s.scalars(select(EmailIn)).all()}
    assert rows["<sq@x>"].subject == "Pause new entries" and rows["<sq@x>"].authenticated
    p = rows["<p@x>"]
    assert (p.from_addr, p.subject, p.body_text, p.authenticated) == ("*@gmail.com", None, None, False)
    assert "Dinner" not in (p.auth_results or "") + (p.outcome or "") and p.outcome.startswith("ignored: sender_not_authorised")
    g = rows["<g@x>"]
    assert g.from_addr == "grader@pg27.mesaschool.co" and g.subject is None and g.body_text is None
    f = rows["<f@x>"]  # spoof of the squad address: kept in full so the attempt is auditable, never authenticated
    assert f.subject == "Switch to live" and f.body_text and not f.authenticated


def test_personal_mail_is_still_recorded_once(gmail_settings):
    sf = make_db()
    msgs = {b"1": raw(frm="friend@yahoo.example", mid="<y@x>")}
    sync_inbox(sf, gmail_settings, imap_factory=lambda s: FakeIMAP(msgs))
    r = sync_inbox(sf, gmail_settings, imap_factory=lambda s: FakeIMAP(msgs))
    assert (r.new, r.duplicate) == (0, 1)


def test_verdict_text_injected_through_a_quoted_mailfrom_or_comment_is_ignored():
    evil = ('mx.google.com; spf=pass (google.com: domain of "x;dkim=pass header.i=@pg27.mesaschool.co;"@evil.example '
            'designates 1.2.3.4 as permitted sender) smtp.mailfrom="x;dkim=pass header.i=@pg27.mesaschool.co;"@evil.example; '
            'dmarc=fail (p=NONE sp=NONE dis=NONE) header.from=pg27.mesaschool.co')
    auth = authentication_from_headers(parsed(raw(auth_headers=(evil,))))
    assert auth["dkim"] != "pass" and auth["dmarc"] == "fail"
    assert sender_check({"from": SQUAD, "authentication": auth})[0] is False
