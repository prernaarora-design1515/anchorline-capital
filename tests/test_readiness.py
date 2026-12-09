"""`anchorline check-env`: derived from settings, never prints values, catches unsafe config."""

from __future__ import annotations

from anchorline.config import IngestSettings, MailSettings, WebSettings, WorkerSettings
from anchorline.ops.readiness import check, format_report, load_values, readiness

NEON_DIRECT = "postgresql://app:secretpw@ep-x-123.eu-central-1.aws.neon.tech/db?sslmode=require"
NEON_POOLED = "postgresql://ro:secretpw@ep-x-123-pooler.eu-central-1.aws.neon.tech/db?sslmode=require"

FULL = {
    "ALPACA_API_KEY_ID": "SENTINEL_KEYID",
    "ALPACA_API_SECRET_KEY": "SENTINEL_SECRET",
    "GEMINI_API_KEY": "SENTINEL_GEMINI",
    "GMAIL_APP_PASSWORD": "SENTINEL_GMAILPW",
    "MAIL_ADDRESS": "anchorline.bot@gmail.com",
    "REPORT_RECIPIENTS": "a@example.test, b@example.test",
    "EDGAR_CONTACT_EMAIL": "ops@example.test",
    "DATABASE_URL": NEON_DIRECT,
    "DATABASE_URL_READONLY": NEON_POOLED,
    "LLM_DAILY_BUDGET_USD": "0",
}


def by_name(rows):
    return {r.name: r for r in rows}


def test_every_settings_field_is_covered():
    names = {r.name for r in check({})}
    for cls in (IngestSettings, MailSettings, WorkerSettings, WebSettings):
        for f in cls.model_fields:
            assert f.upper() in names


def test_values_are_never_printed():
    out = format_report(check(FULL))
    for v in FULL.values():
        if "@" not in v and v not in ("0",):
            assert v not in out
    assert "secretpw" not in out and "neon.tech" not in out


def test_full_config_is_ready():
    rows = check(FULL)
    assert all(readiness(rows).values()), [(r.name, r.status, r.note) for r in rows if r.status in ("missing", "invalid")]


def test_ingest_ready_with_only_db_and_edgar():
    rows = check({"DATABASE_URL": "sqlite:///x.db", "EDGAR_CONTACT_EMAIL": "ops@example.test"})
    r = readiness(rows)
    assert r["ingest"] and not r["worker"] and not r["dashboard"]


def test_live_alpaca_url_is_invalid():
    rows = by_name(check({**FULL, "ALPACA_BASE_URL": "https://api.alpaca.markets"}))
    assert rows["ALPACA_BASE_URL"].status == "invalid"
    assert not readiness(list(rows.values()))["worker"]


def test_pooled_host_rejected_for_worker():
    rows = by_name(check({**FULL, "DATABASE_URL": NEON_POOLED.replace("ro:", "app:")}))
    assert rows["DATABASE_URL"].status == "invalid"
    assert "DIRECT" in rows["DATABASE_URL"].note


def test_dashboard_must_not_reuse_read_write_url():
    rows = by_name(check({**FULL, "DATABASE_URL_READONLY": NEON_DIRECT}))
    assert rows["DATABASE_URL_READONLY"].status == "invalid"


def test_neon_without_ssl_is_invalid():
    rows = by_name(check({**FULL, "DATABASE_URL": NEON_DIRECT.replace("?sslmode=require", "")}))
    assert rows["DATABASE_URL"].status == "invalid"


def test_bad_emails_and_dates():
    rows = by_name(check({**FULL, "REPORT_RECIPIENTS": "ok@example.test, nope", "TRADING_START_DATE": "14/12/2026"}))
    assert rows["REPORT_RECIPIENTS"].status == "invalid"
    assert rows["TRADING_START_DATE"].status == "invalid"


def test_positive_llm_budget_warns_under_zero_spend():
    rows = by_name(check({**FULL, "LLM_DAILY_BUDGET_USD": "5"}))
    assert rows["LLM_DAILY_BUDGET_USD"].status == "warn"


def test_env_file_read_and_environment_wins(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text("MAIL_ADDRESS=file@example.test\nGEMINI_API_KEY=\n", encoding="utf-8")
    monkeypatch.setenv("MAIL_ADDRESS", "env@example.test")
    vals = load_values(f)
    assert vals["MAIL_ADDRESS"] == "env@example.test"
    assert by_name(check(vals))["GEMINI_API_KEY"].status == "missing"
    assert load_values(tmp_path / "absent.env") is not None


def test_transport_secret_is_required_for_selected_transport():
    base = {k: v for k, v in FULL.items() if k != "GMAIL_APP_PASSWORD"}
    rows = by_name(check(base))
    assert rows["GMAIL_APP_PASSWORD"].status == "missing"
    assert not readiness(list(rows.values()))["mail"]
    rows = by_name(check({**base, "MAIL_TRANSPORT": "resend", "RESEND_API_KEY": "re_x"}))
    assert rows["GMAIL_APP_PASSWORD"].status == "default" and rows["RESEND_API_KEY"].status == "ok"
    assert readiness(list(rows.values()))["mail"]


def test_bad_transport_value_is_invalid():
    assert by_name(check({**FULL, "MAIL_TRANSPORT": "smtp"}))["MAIL_TRANSPORT"].status == "invalid"


# ---------------------------------------------------------------- .env.example and env-init
from pathlib import Path  # noqa: E402

from anchorline.ops.readiness import all_fields, init_env  # noqa: E402

REPO = Path(__file__).resolve().parents[1]


def _example_names():
    names = set()
    for line in (REPO / ".env.example").read_text(encoding="utf-8").splitlines():
        body = line.lstrip("# ").strip()
        if "=" in body and body.split("=", 1)[0].isupper():
            names.add(body.split("=", 1)[0])
    return names


def test_env_example_lists_exactly_the_settings_fields():
    fields = set(all_fields())
    names = _example_names()
    assert fields - names == set(), "missing from .env.example"
    assert names - fields == set(), ".env.example has names the code does not read"


def test_env_example_has_no_values_for_secrets():
    for line in (REPO / ".env.example").read_text(encoding="utf-8").splitlines():
        if line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        if all_fields()[name]["secret"]:
            assert value == "", f"{name} must be blank in .env.example"


def test_env_example_is_free_tier_and_paper_safe():
    vals = dict(l.split("=", 1) for l in (REPO / ".env.example").read_text(encoding="utf-8").splitlines()
                if l and not l.startswith("#") and "=" in l)
    assert vals["LLM_DAILY_BUDGET_USD"] == "0"
    assert vals["ALPACA_BASE_URL"] == "https://paper-api.alpaca.markets"
    assert vals["DRY_RUN"] == "true" and vals["MAIL_TRANSPORT"] == "gmail"


def test_env_init_never_overwrites_existing_values(tmp_path):
    target = tmp_path / ".env"
    target.write_text("ALPACA_API_KEY_ID=KEEP_ME\nDATABASE_URL=sqlite:///x.db", encoding="utf-8")  # no trailing newline
    added = init_env(REPO / ".env.example", target)
    text = target.read_text(encoding="utf-8")
    assert "ALPACA_API_KEY_ID=KEEP_ME" in text and text.count("ALPACA_API_KEY_ID=") == 1
    assert "DATABASE_URL=sqlite:///x.db\n" in text
    assert "ALPACA_API_KEY_ID" not in added and "GEMINI_API_KEY" in added
    assert init_env(REPO / ".env.example", target) == []  # idempotent


def test_blank_env_value_does_not_satisfy_a_required_secret(tmp_path, monkeypatch):
    import pytest
    from pydantic import ValidationError

    from anchorline.config import SignalSettings

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("DATABASE_URL=sqlite://\nEDGAR_CONTACT_EMAIL=ops@example.test\n"
                                   "ALPACA_API_KEY_ID=\nALPACA_API_SECRET_KEY=\nGEMINI_API_KEY=\n", encoding="utf-8")
    with pytest.raises(ValidationError) as e:
        SignalSettings()
    missing = {".".join(map(str, err["loc"])) for err in e.value.errors()}
    assert {"alpaca_api_key_id", "alpaca_api_secret_key", "gemini_api_key"} <= missing
