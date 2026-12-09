from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _scanner():
    spec = importlib.util.spec_from_file_location("scan_secrets", ROOT / "scripts" / "scan_secrets.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_scanner_detects_fake_secrets():
    s = _scanner()
    sample = "ANTHROPIC_API_KEY=sk-ant-" + "a" * 30 + "\nkey PK" + "A1B2C3D4E5F6G7H8J9"
    labels = {h.split(": ")[1] for h in s.scan_text("x", sample)}
    assert {"anthropic_key", "alpaca_key_id", "assigned_secret"} <= labels


def test_env_example_has_no_values_for_secrets():
    s = _scanner()
    assert s.scan_text(".env.example", (ROOT / ".env.example").read_text()) == []


def test_repo_worktree_is_clean():
    s = _scanner()
    assert s.scan_worktree() == []


def test_dotenv_is_gitignored():
    r = subprocess.run(["git", "check-ignore", ".env"], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0
