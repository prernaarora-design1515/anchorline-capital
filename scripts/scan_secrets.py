"""Fail if any tracked (or staged) file, or any commit in git history, looks like it holds a secret.

Usage:
  python scripts/scan_secrets.py            # tracked + staged files
  python scripts/scan_secrets.py --history  # also every blob in git history
Exit code 1 on any finding. Used by the pre-commit hook and the test suite.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

PATTERNS = {
    "anthropic_key": re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}"),
    "alpaca_key_id": re.compile(r"\b(?:PK|AK)[A-Z0-9]{16,}\b"),
    "private_key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "postgres_url_with_password": re.compile(r"postgres(?:ql)?(?:\+\w+)?://[^:\s/]+:(?!pw@|p@|password@|secretpw@|hunter2@|\*\*\*@)[^@\s]{6,}@[^/\s]+\.[a-z]{2,}"),
    "assigned_secret": re.compile(
        r"^(?:ALPACA_API_SECRET_KEY|ALPACA_API_KEY_ID|ANTHROPIC_API_KEY|MAIL_APP_PASSWORD)[ \t]*=[ \t]*\S+", re.M
    ),
}
SKIP_SUFFIXES = {".png", ".jpg", ".ico", ".lock"}
FORBIDDEN_FILES = {".env"}


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def scan_text(name: str, text: str) -> list[str]:
    hits = []
    for label, rx in PATTERNS.items():
        for m in rx.finditer(text):
            hits.append(f"{name}: {label}: {m.group(0)[:12]}...")
    return hits


def scan_worktree() -> list[str]:
    files = set(_git("ls-files").split()) | set(_git("diff", "--cached", "--name-only").split())
    findings = []
    for f in sorted(files):
        if Path(f).name in FORBIDDEN_FILES:
            findings.append(f"{f}: forbidden file is tracked")
            continue
        p = ROOT / f
        if not p.is_file() or p.suffix in SKIP_SUFFIXES:
            continue
        findings += scan_text(f, p.read_text(encoding="utf-8", errors="ignore"))
    return findings


def scan_history() -> list[str]:
    findings = []
    try:
        revs = _git("rev-list", "--all").split()
    except subprocess.CalledProcessError:
        return findings
    seen: set[str] = set()
    for rev in revs:
        for line in _git("ls-tree", "-r", rev).splitlines():
            _mode, _type, rest = line.split(" ", 2)
            sha, path = rest.split("\t", 1)
            if sha in seen:
                continue
            seen.add(sha)
            if Path(path).name in FORBIDDEN_FILES:
                findings.append(f"{rev[:8]}:{path}: forbidden file in history")
                continue
            if Path(path).suffix in SKIP_SUFFIXES:
                continue
            blob = subprocess.run(["git", "cat-file", "-p", sha], cwd=ROOT, capture_output=True, check=True).stdout
            findings += scan_text(f"{rev[:8]}:{path}", blob.decode("utf-8", errors="ignore"))
    return findings


def main() -> int:
    findings = scan_worktree()
    if "--history" in sys.argv:
        findings += scan_history()
    for f in findings:
        print("SECRET?", f)
    print(f"secret scan: {len(findings)} finding(s)")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
