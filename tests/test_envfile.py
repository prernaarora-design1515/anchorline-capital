"""env-set / db-check helpers: values are written but never printed."""

from __future__ import annotations

from anchorline.ops.envfile import clean_value, mask_url, set_env_value, validate

URL = "postgresql://app_owner:secretpw@ep-cool-name-123456.us-east-2.aws.neon.tech/anchorline?sslmode=require&channel_binding=require"


def test_mask_hides_password():
    m = mask_url(URL)
    assert "secretpw" not in m and "ep-cool-name-123456.us-east-2.aws.neon.tech" in m and "app_owner" in m


def test_clean_accepts_neon_psql_snippet():
    assert clean_value(f"psql '{URL}'\n") == URL


def test_validate_direct_vs_pooler():
    assert validate("DATABASE_URL", URL) is None
    assert "DIRECT" in validate("DATABASE_URL", URL.replace("-123456.", "-123456-pooler."))
    assert validate("DATABASE_URL", URL.split("?")[0])  # Neon needs sslmode=require


def test_set_env_value_replaces_one_line_and_backs_up(tmp_path):
    env = tmp_path / ".env"
    env.write_text("ENVIRONMENT=development\nDATABASE_URL=sqlite:///x.db\n# DATABASE_URL=commented\nDATABASE_URL=dup\n", encoding="utf-8")
    backup = set_env_value(env, "DATABASE_URL", URL)
    text = env.read_text(encoding="utf-8")
    assert text.count("DATABASE_URL=") == 2 and f"DATABASE_URL={URL}" in text and "# DATABASE_URL=commented" in text
    assert "sqlite:///x.db" in backup.read_text(encoding="utf-8") and backup.name == ".env.bak"


def test_env_set_cli_never_prints_the_secret(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from anchorline import cli as cli_mod
    import anchorline.ops.envfile as ef

    monkeypatch.setattr(ef, "read_clipboard", lambda: f"psql '{URL}'")
    env = tmp_path / ".env"
    env.write_text("DATABASE_URL=sqlite:///x.db\n", encoding="utf-8")
    r = CliRunner().invoke(cli_mod.cli, ["env-set", "DATABASE_URL", "--from-clipboard", "--env-file", str(env)])
    assert r.exit_code == 0, r.output
    assert "secretpw" not in r.output and "***" in r.output
    assert f"DATABASE_URL={URL}" in env.read_text(encoding="utf-8")
    monkeypatch.setattr(ef, "read_clipboard", lambda: URL.replace("-123456.", "-123456-pooler."))
    r2 = CliRunner().invoke(cli_mod.cli, ["env-set", "DATABASE_URL", "--from-clipboard", "--env-file", str(env)])
    assert r2.exit_code == 2 and "secretpw" not in r2.output
