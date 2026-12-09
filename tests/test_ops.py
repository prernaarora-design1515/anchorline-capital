"""Operational tooling: sender check, inbox sync (dedup + restart), DB copy, ticker re-check."""

from __future__ import annotations

import json

import httpx
import pytest
from sqlalchemy import create_engine, func, select, text

from anchorline.config import IngestSettings, MailSettings
from anchorline.db.models import Base, EmailIn, NewsItem, NewsItemTicker
from anchorline.email.inbox import sender_check, sync_inbox
from anchorline.news.ingest import run_ingest
from anchorline.ops.alpaca_check import recheck_tickers
from anchorline.ops.copy_db import AlreadyCopied, CopyRefused, copy_all, counts

from newshelp import NOW, Internet, fresh_cik_cache, make_db

SQUAD = "squad_1@pg27.mesaschool.co"
GOOD = {"spf": "pass", "dkim": "pass", "dmarc": "gray"}


# ---------------------------------------------------------------- sender authentication (M6 rule)
@pytest.mark.parametrize(
    "frm, auth, ok, reason",
    [
        (f"Karthik <{SQUAD}>", GOOD, True, "authenticated"),
        (SQUAD.upper(), GOOD, True, "authenticated"),
        (f"Karthik <{SQUAD}>", {"spf": "gray", "dkim": "pass", "dmarc": "gray"}, True, "authenticated"),
        (f"{SQUAD} <attacker@evil.test>", GOOD, False, "from_not_single_address"),  # display-name spoof
        (f"\"{SQUAD}\" <attacker@evil.test>", GOOD, False, "sender_not_authorised"),  # quoted display-name spoof
        ("Karthik <squad_1@pg27.mesaschool.co.evil.test>", GOOD, False, "sender_not_authorised"),  # look-alike
        ("squad_1@pg27-mesaschool.co", GOOD, False, "sender_not_authorised"),
        (f"Karthik <{SQUAD}>", {"spf": "pass", "dkim": "gray", "dmarc": "gray"}, False, "dkim_gray"),
        (f"Karthik <{SQUAD}>", {"spf": "pass", "dkim": "fail", "dmarc": "fail"}, False, "dkim_fail"),
        (f"Karthik <{SQUAD}>", {"spf": "fail", "dkim": "pass", "dmarc": "pass"}, False, "spf_fail"),
        (f"Karthik <{SQUAD}>", None, False, "no_authentication_results"),
        (f"{SQUAD}, other@x.test", GOOD, False, "from_not_single_address"),
        ("", GOOD, False, "from_not_single_address"),
    ],
)
def test_sender_check(frm, auth, ok, reason):
    assert sender_check({"from": frm, "authentication": auth}) == (ok, reason)


def test_dmarc_pass_alone_is_not_enough():
    assert sender_check({"from": SQUAD, "authentication": {"spf": "pass", "dkim": "gray", "dmarc": "pass"}})[0] is False


# ---------------------------------------------------------------- inbox sync
class FakeResend:
    def __init__(self, messages):
        self.messages = messages  # list of full messages (newest first)
        self.fail_ids: set[str] = set()

    def handler(self, req: httpx.Request) -> httpx.Response:
        if req.url.path == "/emails/receiving":
            meta = [{k: m[k] for k in ("id", "message_id", "from", "subject", "created_at")} for m in self.messages]
            return httpx.Response(200, json={"object": "list", "has_more": False, "data": meta})
        mid = req.url.path.rsplit("/", 1)[1]
        if mid in self.fail_ids:
            return httpx.Response(500, json={"message": "boom"})
        m = next(m for m in self.messages if m["id"] == mid)
        return httpx.Response(200, json=m)

    def client(self) -> httpx.Client:
        return httpx.Client(base_url="https://api.resend.com", transport=httpx.MockTransport(self.handler))


def _msg(i, frm, mid=None, auth=GOOD):
    return {"id": f"r{i}", "message_id": mid or f"<m{i}@x.test>", "from": frm, "subject": f"s{i}",
            "created_at": "2026-12-09T10:00:00Z", "text": f"body {i}", "authentication": auth}


@pytest.fixture
def mail_settings(monkeypatch) -> MailSettings:
    monkeypatch.setenv("MAIL_TRANSPORT", "resend")
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    monkeypatch.setenv("MAIL_ADDRESS", "system@example.test")
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("HTTP_RETRY_ATTEMPTS", "1")
    return MailSettings()


def test_inbox_sync_exactly_once_and_duplicate_delivery(mail_settings):
    sf = make_db()
    fake = FakeResend([_msg(1, f"Karthik <{SQUAD}>"), _msg(2, "spoof <x@evil.test>"),
                       _msg(3, f"Karthik <{SQUAD}>", mid="<m1@x.test>")])  # same Message-ID delivered twice
    r1 = sync_inbox(sf, mail_settings, http=fake.client())
    assert (r1.listed, r1.new, r1.duplicate, r1.authenticated) == (3, 2, 1, 1)
    r2 = sync_inbox(sf, mail_settings, http=fake.client())  # e.g. after a worker restart
    assert (r2.new, r2.duplicate) == (0, 3)
    with sf() as s:
        rows = s.scalars(select(EmailIn).order_by(EmailIn.id)).all()
        assert [r.authenticated for r in rows] == [True, False]
        assert json.loads(rows[1].auth_results)["check"] == "sender_not_authorised"


def test_inbox_sync_recovers_after_failure(mail_settings):
    sf = make_db()
    fake = FakeResend([_msg(1, SQUAD), _msg(2, SQUAD)])
    fake.fail_ids = {"r2"}
    r1 = sync_inbox(sf, mail_settings, http=fake.client())
    assert r1.new == 1 and r1.errors
    fake.fail_ids = set()
    r2 = sync_inbox(sf, mail_settings, http=fake.client())
    assert r2.new == 1 and r2.duplicate == 1
    with sf() as s:
        assert s.scalar(select(func.count()).select_from(EmailIn)) == 2


# ---------------------------------------------------------------- DB copy
def _file_engine(tmp_path, name, with_data=False, settings=None):
    eng = create_engine(f"sqlite:///{tmp_path / name}")
    Base.metadata.create_all(eng)
    with eng.begin() as c:
        c.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32))"))
        c.execute(text("INSERT INTO alembic_version VALUES ('0002')"))
    return eng


@pytest.fixture
def ingest_settings(monkeypatch) -> IngestSettings:
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("EDGAR_CONTACT_EMAIL", "ops@example.test")
    monkeypatch.setenv("ALPACA_API_KEY_ID", "k")
    monkeypatch.setenv("ALPACA_API_SECRET_KEY", "s")
    return IngestSettings()


def test_copy_preserves_ids_relationships_and_counts(tmp_path, ingest_settings):
    from sqlalchemy.orm import sessionmaker

    src = _file_engine(tmp_path, "src.db")
    sf = sessionmaker(bind=src, expire_on_commit=False)
    run_ingest(sf, ingest_settings, fetcher=Internet().fetcher(), now=NOW, force=True, cik_cache=fresh_cik_cache())
    dst = _file_engine(tmp_path, "dst.db")
    result = copy_all(src, dst)
    assert all(c.ok for c in result) and sum(c.source for c in result) > 20
    q = text("SELECT n.id, n.external_id, n.dedup_group, t.symbol, n.published_at FROM news_items n "
             "LEFT JOIN news_item_tickers t ON t.news_item_id = n.id ORDER BY n.id, t.symbol")
    with src.connect() as a, dst.connect() as b:
        assert a.execute(q).all() == b.execute(q).all()


def test_copy_retry_after_success_writes_nothing(tmp_path, ingest_settings):
    from sqlalchemy.orm import sessionmaker

    src = _file_engine(tmp_path, "src.db")
    run_ingest(sessionmaker(bind=src), ingest_settings, fetcher=Internet().fetcher(), now=NOW, force=True,
               cik_cache=fresh_cik_cache())
    dst = _file_engine(tmp_path, "dst.db")
    first = copy_all(src, dst)
    with pytest.raises(AlreadyCopied):
        copy_all(src, dst)
    assert [c.target for c in counts(src, dst)] == [c.target for c in first]  # no duplicates


def test_copy_refuses_non_empty_target(tmp_path, ingest_settings):
    from sqlalchemy.orm import sessionmaker

    src = _file_engine(tmp_path, "src.db")
    dst = _file_engine(tmp_path, "dst.db")
    sf = sessionmaker(bind=dst)
    run_ingest(sf, ingest_settings, fetcher=Internet().fetcher(), now=NOW, force=True, only=["bea_releases"],
               cik_cache=fresh_cik_cache())
    with pytest.raises(CopyRefused, match="not empty"):
        copy_all(src, dst)


def test_copy_refuses_schema_mismatch(tmp_path):
    src = _file_engine(tmp_path, "src.db")
    dst = create_engine(f"sqlite:///{tmp_path / 'dst.db'}")
    with pytest.raises(CopyRefused, match="revisions differ"):
        copy_all(src, dst)


# ---------------------------------------------------------------- ticker re-check after keys arrive
def test_recheck_turns_unverified_into_verdicts(monkeypatch, ingest_settings):
    sf = make_db()
    no_keys = ingest_settings.model_copy(update={"alpaca_api_key_id": None, "alpaca_api_secret_key": None})
    run_ingest(sf, no_keys, fetcher=Internet().fetcher(), now=NOW, force=True, cik_cache=fresh_cik_cache())
    with sf() as s:
        assert s.scalar(select(func.count()).select_from(NewsItemTicker).where(NewsItemTicker.eligible.is_(None))) > 0
    counts, eligible = recheck_tickers(sf, ingest_settings, Internet().fetcher(), now=NOW)
    assert eligible == ["ACME"]
    with sf() as s:
        assert s.scalar(select(func.count()).select_from(NewsItemTicker)
                        .where(NewsItemTicker.ineligible_reason == "unverified")) == 0
        assert s.scalar(select(func.count()).select_from(NewsItem)) > 0
