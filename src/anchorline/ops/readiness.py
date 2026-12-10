"""`anchorline check-env`: which configuration is present, missing or malformed.

Offline and static: it reads the environment and `.env`, makes NO network call and never
prints a value (secrets or not), only the variable name, a status and a short reason.
Live proof of each credential is `anchorline doctor` / `alpaca-check` / `mail-check`.

The variable list is derived from the settings classes in `config.py`, so this command cannot
drift from what the code actually reads (a test asserts every settings field is covered).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from dotenv import dotenv_values

from anchorline.config import (
    IngestSettings, MailSettings, PaperGuardError, SignalSettings, WebSettings, WorkerSettings, assert_paper,
)

EMAIL_RE = re.compile(r"^[^@\s,]+@[^@\s,]+\.[^@\s,]+$")

# Which settings class each component loads. `required` = no default in that class.
COMPONENTS: dict[str, type] = {
    "ingest": IngestSettings,  # anchorline ingest
    "signals": SignalSettings,  # anchorline signals (M2)
    "mail": MailSettings,  # mail-check / inbox-sync
    "worker": WorkerSettings,  # worker, doctor, trading
    "dashboard": WebSettings,  # Vercel
}

GROUPS: dict[str, str] = {
    "GEMINI_API_KEY": "Gemini",
    "GEMINI_MODEL_TRIAGE": "Gemini",
    "GEMINI_MODEL_DECISION": "Gemini",
    "PRICE_TRIAGE_INPUT_PER_MTOK": "Gemini",
    "PRICE_TRIAGE_OUTPUT_PER_MTOK": "Gemini",
    "PRICE_DECISION_INPUT_PER_MTOK": "Gemini",
    "PRICE_DECISION_OUTPUT_PER_MTOK": "Gemini",
    "LLM_DAILY_BUDGET_USD": "Gemini",
    "ALPACA_BASE_URL": "Alpaca",
    "ALPACA_API_KEY_ID": "Alpaca",
    "ALPACA_API_SECRET_KEY": "Alpaca",
    "DATABASE_URL": "Neon",
    "DATABASE_URL_READONLY": "Neon",
    "FAMILY_SHARE_NUMERATOR": "Worker and deployment",
    "FAMILY_SHARE_DENOMINATOR": "Worker and deployment",
    "GEMINI_MODEL_TRIAGE_FALLBACK": "Gemini",
    "GEMINI_MODEL_DECISION_FALLBACK": "Gemini",
    "GEMINI_TRIAGE_RPM": "Gemini",
    "GEMINI_TRIAGE_RPD": "Gemini",
    "GEMINI_DECISION_RPM": "Gemini",
    "GEMINI_DECISION_RPD": "Gemini",
    "MAIL_TRANSPORT": "Email",
    "GMAIL_APP_PASSWORD": "Email",
    "GMAIL_SMTP_HOST": "Email",
    "GMAIL_SMTP_PORT": "Email",
    "GMAIL_IMAP_HOST": "Email",
    "GMAIL_IMAP_PORT": "Email",
    "GMAIL_SYNC_DAYS": "Email",
    "RESEND_API_KEY": "Email",
    "RESEND_API_BASE": "Email",
    "MAIL_ADDRESS": "Email",
    "REPORT_RECIPIENTS": "Email",
    "REPORT_TIME_ET": "Email",
    "PILOT_STARTING_EQUITY": "Email",
}
GROUP_ORDER = ["Gemini", "Alpaca", "Neon", "Email", "Application", "Worker and deployment"]
# Required only for the selected MAIL_TRANSPORT (enforced by MailConfig's validator).
TRANSPORT_SECRET = {"gmail": "GMAIL_APP_PASSWORD", "resend": "RESEND_API_KEY"}
WORKER_DEPLOY = {"DRY_RUN", "KILL_SWITCH", "TRADING_START_DATE", "ENVIRONMENT", "LOG_LEVEL"}


@dataclass
class VarStatus:
    name: str
    group: str
    status: str  # ok | missing | invalid | default | warn
    needed_by: list[str]
    secret: bool
    note: str = ""


def all_fields() -> dict[str, dict]:
    """name -> {secret, required_by[], optional_in[]} gathered from the settings classes."""
    out: dict[str, dict] = {}
    for comp, cls in COMPONENTS.items():
        for fname, f in cls.model_fields.items():
            name = fname.upper()
            d = out.setdefault(name, {"secret": False, "required_by": [], "used_by": []})
            d["used_by"].append(comp)
            if f.is_required():
                d["required_by"].append(comp)
            if "SecretStr" in str(f.annotation):
                d["secret"] = True
    return out


def group_of(name: str) -> str:
    if name in GROUPS:
        return GROUPS[name]
    if name in WORKER_DEPLOY:
        return "Worker and deployment"
    return "Application"


def _email(v: str) -> str | None:
    return None if EMAIL_RE.match(v.strip()) else "not a valid email address"


def _emails(v: str) -> str | None:
    parts = [p.strip() for p in v.split(",") if p.strip()]
    bad = [i for i, p in enumerate(parts) if not EMAIL_RE.match(p)]
    return f"entry {bad[0] + 1} is not a valid email address" if bad else None


def _paper(v: str) -> str | None:
    try:
        assert_paper(v)
    except PaperGuardError:
        return "must be https://paper-api.alpaca.markets (paper only, rule 1)"
    return None


def _db(v: str, *, readonly: bool) -> str | None:
    if v.startswith("sqlite"):
        return None if not readonly else "dashboard needs Postgres, not SQLite"
    u = urlparse(v)
    if u.scheme not in ("postgres", "postgresql", "postgresql+psycopg"):
        return "must start with postgresql:// (or sqlite:/// for local development)"
    if not u.hostname or not u.username or not u.password:
        return "missing host, user or password"
    if u.hostname.endswith("neon.tech") and "sslmode=require" not in (u.query or ""):
        return "Neon needs ?sslmode=require"
    pooled = "-pooler" in u.hostname
    if not readonly and pooled:
        return "worker needs the DIRECT host (no '-pooler'): advisory locks need a session"
    return None


def _bool(v: str) -> str | None:
    return None if v.strip().lower() in {"true", "false", "1", "0", "yes", "no", "on", "off"} else "must be true or false"


def _float_ge0(v: str) -> str | None:
    try:
        return None if float(v) >= 0 else "must be ≥ 0"
    except ValueError:
        return "must be a number"


def _date(v: str) -> str | None:
    try:
        date.fromisoformat(v.strip())
    except ValueError:
        return "must be YYYY-MM-DD"
    return None


def _nonblank(v: str) -> str | None:
    return None if v.strip() else "is blank"


VALIDATORS: dict[str, Callable[[str], str | None]] = {
    "ALPACA_BASE_URL": _paper,
    "EDGAR_CONTACT_EMAIL": _email,
    "MAIL_ADDRESS": _email,
    "REPORT_RECIPIENTS": _emails,
    "DATABASE_URL": lambda v: _db(v, readonly=False),
    "DATABASE_URL_READONLY": lambda v: _db(v, readonly=True),
    "DRY_RUN": _bool,
    "KILL_SWITCH": _bool,
    "TRADING_START_DATE": _date,
    "LLM_DAILY_BUDGET_USD": _float_ge0,
    "MAIL_TRANSPORT": lambda v: None if v.strip().lower() in TRANSPORT_SECRET else "must be gmail or resend",
}


def load_values(env_file: Path | None) -> dict[str, str]:
    vals: dict[str, str] = {}
    if env_file and env_file.exists():
        vals.update({k.upper(): (v or "") for k, v in dotenv_values(env_file).items()})
    for k, v in os.environ.items():  # real environment wins, as in pydantic-settings
        vals[k.upper()] = v
    return vals


def check(values: dict[str, str]) -> list[VarStatus]:
    rows: list[VarStatus] = []
    for name, meta in all_fields().items():
        needed = meta["required_by"]
        v = values.get(name)
        st = VarStatus(name, group_of(name), "ok", needed, meta["secret"])
        if v is None or v.strip() == "":
            if needed:
                st.status, st.note = "missing", "required by " + ", ".join(needed)
            else:
                st.status, st.note = "default", "not set; code default used"
        else:
            err = VALIDATORS.get(name, _nonblank)(v)
            if err:
                st.status, st.note = "invalid", err
        rows.append(st)
    _cross_checks(values, rows)
    order = {g: i for i, g in enumerate(GROUP_ORDER)}
    rows.sort(key=lambda r: (order.get(r.group, 99), r.name))
    return rows


def _cross_checks(values: dict[str, str], rows: list[VarStatus]) -> None:
    by = {r.name: r for r in rows}
    transport = (values.get("MAIL_TRANSPORT") or "gmail").strip().lower()
    need = TRANSPORT_SECRET.get(transport)
    if need in by and by[need].status == "default":
        r = by[need]
        r.status, r.needed_by, r.note = "missing", ["mail", "worker"], f"required by mail, worker (MAIL_TRANSPORT={transport})"
    mail = (values.get("MAIL_ADDRESS") or "").strip().lower()
    if transport == "gmail" and mail and "MAIL_ADDRESS" in by and by["MAIL_ADDRESS"].status == "ok"             and not mail.endswith(("@gmail.com", "@googlemail.com")):
        by["MAIL_ADDRESS"].status, by["MAIL_ADDRESS"].note = "warn", "not a @gmail.com address; app passwords may be unavailable on school/work accounts"
    rw, ro = values.get("DATABASE_URL", ""), values.get("DATABASE_URL_READONLY", "")
    if rw and ro and rw.strip() == ro.strip() and "DATABASE_URL_READONLY" in by:
        r = by["DATABASE_URL_READONLY"]
        r.status, r.note = "invalid", "same as DATABASE_URL: the dashboard must use the read-only role"
    budget = values.get("LLM_DAILY_BUDGET_USD")
    if "LLM_DAILY_BUDGET_USD" in by and budget not in (None, "") and _float_ge0(budget) is None and float(budget) > 0:
        r = by["LLM_DAILY_BUDGET_USD"]
        r.status, r.note = "warn", "above 0: zero-spend policy expects 0 (free tier only)"
    dry = values.get("DRY_RUN", "true").strip().lower()
    if "DRY_RUN" in by and dry in {"false", "0", "no", "off"}:
        r = by["DRY_RUN"]
        if r.status == "ok" or r.status == "default":
            r.status, r.note = "warn", "paper orders will be sent (still paper only)"


def readiness(rows: list[VarStatus]) -> dict[str, bool]:
    """Component -> every required variable present and valid."""
    out = {}
    for comp, cls in COMPONENTS.items():
        names = {f.upper() for f in cls.model_fields}
        out[comp] = not any(
            r.name in names and (r.status == "invalid" or (r.status == "missing" and comp in r.needed_by))
            for r in rows
        )
    return out


def format_report(rows: list[VarStatus]) -> str:
    lines, group = [], None
    for r in rows:
        if r.group != group:
            group = r.group
            lines.append(f"\n[{group}]")
        tag = {"ok": "OK     ", "missing": "MISSING", "invalid": "INVALID", "default": "default", "warn": "WARN   "}[r.status]
        kind = " (secret)" if r.secret else ""
        lines.append(f"  {tag}  {r.name}{kind}" + (f"  - {r.note}" if r.note else ""))
    lines.append("\nReady to run:")
    for comp, ok in readiness(rows).items():
        lines.append(f"  {'yes' if ok else 'no '}  {comp}")
    lines.append("\nValues are never printed. Live checks: anchorline doctor | alpaca-check | mail-check")
    return "\n".join(lines)


def init_env(example: Path, target: Path) -> list[str]:
    """Append to `target` every active `NAME=value` line from `example` whose NAME is not yet in
    `target`. Existing lines (and credentials) are never changed or reordered. Returns added names."""
    existing = set()
    if target.exists():
        for line in target.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                existing.add(line.split("=", 1)[0].strip().upper())
    added: list[str] = []
    out: list[str] = []
    for line in example.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            name = line.split("=", 1)[0].strip().upper()
            if name not in existing:
                out.append(line)
                added.append(name)
    if out:
        prefix = ""
        if target.exists() and target.read_text(encoding="utf-8") and not target.read_text(encoding="utf-8").endswith("\n"):
            prefix = "\n"
        with target.open("a", encoding="utf-8") as fh:
            fh.write(prefix + "\n# ---- added by `anchorline env-init` (fill in the blanks; see SETUP.md)\n")
            fh.write("\n".join(out) + "\n")
    return added
