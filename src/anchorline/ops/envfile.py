"""Put a secret into the local .env without it ever being printed, and check the database connection.

`anchorline env-set DATABASE_URL --from-clipboard` reads the value from the Windows clipboard (or a
hidden prompt), validates it, backs up .env (to .env.bak, which git ignores) and replaces only that
one line. Output shows a masked form only (scheme, user, host, database), never the password.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

from anchorline.ops.readiness import VALIDATORS


def mask_url(url: str) -> str:
    try:
        u = urlsplit(url)
        user = u.username or "?"
        return f"{u.scheme}://{user}:***@{u.hostname}{':' + str(u.port) if u.port else ''}{u.path}"
    except ValueError:
        return "<unparseable>"


def read_clipboard() -> str:
    if sys.platform == "win32":
        out = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"], capture_output=True,
                             text=True, timeout=15)
        return (out.stdout or "").strip()
    import tkinter

    r = tkinter.Tk()
    r.withdraw()
    try:
        return r.clipboard_get().strip()
    finally:
        r.destroy()


def clean_value(raw: str) -> str:
    """Accept what Neon's Connect dialog copies: a bare URL or `psql 'postgresql://...'`."""
    v = raw.strip()
    if v.startswith("psql "):
        v = v[5:].strip()
    return v.strip("'\"").strip()


def validate(key: str, value: str) -> str | None:
    fn = VALIDATORS.get(key)
    if fn is None:
        return None
    try:
        return fn(value)
    except Exception as e:  # noqa: BLE001
        return f"invalid ({type(e).__name__})"


def set_env_value(env: Path, key: str, value: str) -> Path | None:
    """Replace (or append) KEY=value in .env. Returns the backup path. Never prints the value."""
    backup = None
    lines = env.read_text(encoding="utf-8").splitlines() if env.exists() else []
    if env.exists():
        backup = env.with_name(env.name + ".bak")
        shutil.copy2(env, backup)
    out, done = [], False
    for line in lines:
        if line.split("=", 1)[0].strip() == key and not line.lstrip().startswith("#"):
            if not done:
                out.append(f"{key}={value}")
                done = True
            continue  # drop duplicates of the same key
        out.append(line)
    if not done:
        out.append(f"{key}={value}")
    env.write_text("\n".join(out) + "\n", encoding="utf-8")
    return backup


def db_check(url: str, *, timeout: int = 15) -> dict:
    """Connect once and report facts that contain no secret."""
    import psycopg

    from anchorline.config import to_sqlalchemy_url

    dsn = to_sqlalchemy_url(url).replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(dsn, connect_timeout=timeout) as c:
        row = c.execute("select current_database(), current_user, split_part(version(), ' ', 2), "
                        "current_setting('ssl', true), pg_is_in_recovery()").fetchone()
        tls = bool(c.pgconn.ssl_in_use)  # client side: this PC to the server (Neon's proxy terminates TLS)
        has_alembic = c.execute("select to_regclass('public.alembic_version') is not null").fetchone()[0]
        rev = c.execute("select version_num from alembic_version").fetchone()[0] if has_alembic else None
        can_write = c.execute("select has_database_privilege(current_user, current_database(), 'CREATE')").fetchone()[0]
    return {"database": row[0], "user": row[1], "server_version": row[2], "tls_from_this_pc": tls,
            "read_only_replica": row[4], "can_create": can_write, "alembic_revision": rev}
