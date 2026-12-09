"""Command line: `anchorline doctor | migrate | worker | ingest | sources`."""

from __future__ import annotations

import sys

import typer

from anchorline.config import PaperGuardError

cli = typer.Typer(add_completion=False, no_args_is_help=True)


def _settings(kind: str = "worker"):
    from pydantic import ValidationError

    from anchorline.config import IngestSettings, MailSettings, SignalSettings, WorkerSettings

    cls = {"ingest": IngestSettings, "mail": MailSettings, "signals": SignalSettings}.get(kind, WorkerSettings)
    try:
        return cls()
    except ValidationError as e:
        # Do not echo input values: they may be secrets.
        msgs = []
        for err in e.errors(include_input=False, include_url=False):
            loc = ".".join(str(p) for p in err["loc"]).upper()
            msgs.append(f"  {loc}: {err['msg']}")
        typer.echo("Configuration error:\n" + "\n".join(msgs), err=True)
        raise typer.Exit(2)


@cli.command()
def doctor(skip_email: bool = typer.Option(False, help="Skip the email send-and-read round trip.")) -> None:
    """Check every external connection. Places no orders."""
    from anchorline.doctor import Deps, format_results, run_doctor
    from anchorline.log import configure_logging

    s = _settings()
    configure_logging("WARNING")
    results = run_doctor(s, Deps(skip={"email"} if skip_email else set()))
    typer.echo(format_results(results))
    raise typer.Exit(0 if all(r.ok for r in results) else 1)


@cli.command("check-env")
def check_env(
    env_file: str = typer.Option(".env", help="Env file to read (real environment variables win)."),
    require: str = typer.Option("", help="Exit 1 unless this component is ready: ingest | mail | worker | dashboard."),
) -> None:
    """Offline readiness check of every setting. Never prints values; makes no network call."""
    from pathlib import Path

    from anchorline.ops.readiness import check, format_report, load_values, readiness

    rows = check(load_values(Path(env_file)))
    typer.echo(format_report(rows))
    invalid = any(r.status == "invalid" for r in rows)
    not_ready = bool(require) and not readiness(rows).get(require, False)
    raise typer.Exit(1 if invalid or not_ready else 0)


@cli.command("env-init")
def env_init(
    example: str = typer.Option(".env.example", help="Template to copy names from."),
    target: str = typer.Option(".env", help="Local env file to complete (created if absent)."),
) -> None:
    """Add any variable missing from .env as a blank (or default) line. Never changes existing values."""
    from pathlib import Path

    from anchorline.ops.readiness import init_env

    added = init_env(Path(example), Path(target))
    typer.echo(f"Added {len(added)} variable(s) to {target}: " + (", ".join(added) if added else "none"))


@cli.command()
def signals(
    replay_hours: float = typer.Option(0, help="Replay mode: evaluate stored news from the last N hours (never traded)."),
    demo: bool = typer.Option(False, help="Offline demo with a FAKE model and FAKE prices; no credentials needed."),
) -> None:
    """M2: turn stored news into proposals (buy/skip with reasons). Places NO orders."""
    from anchorline.log import configure_logging

    configure_logging("WARNING")
    if demo:
        from anchorline.signals.demo import run_demo
        from anchorline.signals.report import format_run

        sf, rep, guard = run_demo()
        typer.echo("OFFLINE DEMO - scripted stand-in for Gemini, fake prices, temporary in-memory database.")
        typer.echo("")
        typer.echo(format_run(sf, rep, guard))
        return

    from datetime import timedelta

    from anchorline.broker.alpaca import BrokerReader, build_trading_client
    from anchorline.news.http import Fetcher
    from anchorline.signals.llm import GeminiClient
    from anchorline.signals.market import AlpacaMarketData
    from anchorline.signals.pipeline import SignalParams, run_signals
    from anchorline.signals.quota import QuotaGuard
    from anchorline.signals.report import format_run
    from anchorline.signals.rules import window_reason
    from anchorline.timeutil import ensure_utc, utcnow

    s = _settings("signals")
    if s.llm_daily_budget_usd > 0:
        typer.echo("WARNING: LLM_DAILY_BUDGET_USD > 0 allows paid Gemini usage; the zero-spend policy expects 0.", err=True)
    sf = _session_factory(s)
    now = utcnow()
    broker = BrokerReader(build_trading_client(s), attempts=s.http_retry_attempts)
    holdings = {p.symbol for p in broker.positions()}
    open_buys = broker.open_buy_symbols()
    today = [d for d in broker.calendar(now.date() - timedelta(days=7), now.date() + timedelta(days=1))]
    session = next((d for d in today if d.date == now.date()), None)
    prev = [d for d in today if d.date < now.date()]
    from zoneinfo import ZoneInfo

    et = ZoneInfo("America/New_York")
    so = session.open.replace(tzinfo=et) if session and session.open.tzinfo is None else (session.open if session else None)
    sc = session.close.replace(tzinfo=et) if session and session.close.tzinfo is None else (session.close if session else None)
    pc = None
    if prev:
        pcl = prev[-1].close
        pc = ensure_utc(pcl.replace(tzinfo=et) if pcl.tzinfo is None else pcl)
    why = window_reason(now, so, sc, trading_start_date=s.trading_start_date, environment=s.environment,
                        kill_switch=s.kill_switch, final_day=__import__("datetime").date(2026, 12, 18))
    mode = "replay" if replay_hours else "live"
    params = SignalParams(lookback_hours=replay_hours or 24, freshness_hours=replay_hours or 4)
    fetcher = Fetcher(user_agent=s.edgar_user_agent, timeout=s.http_timeout_seconds, attempts=s.http_retry_attempts)
    guard = QuotaGuard(sf, s)
    rep = run_signals(sf, s, GeminiClient(s.gemini_api_key.get_secret_value()), AlpacaMarketData(s, fetcher),
                      now=now, mode=mode, params=params, holdings=holdings, open_orders=open_buys,
                      window_reason=why, prev_close=pc, guard=guard)
    if mode == "live" and why:
        typer.echo(f"Entry window closed ({why}): candidates counted, no LLM calls made.")
    typer.echo(format_run(sf, rep, guard))


@cli.command()
def execute(
    demo: bool = typer.Option(False, help="Offline demo: scripted model, fake prices, FAKE broker; no credentials."),
) -> None:
    """M3: one execution cycle (reconcile, manage exits, risk-check and submit entries) on the PAPER account.

    With DRY_RUN=true (the default) the risk engine runs and records everything but sends no order.
    """
    from anchorline.log import configure_logging

    configure_logging("WARNING")
    if demo:
        from anchorline.execution.demo import run_exec_demo

        typer.echo("OFFLINE DEMO - scripted stand-in for Gemini, fake prices, FAKE broker, in-memory database.")
        for line in run_exec_demo():
            typer.echo(line)
        return
    from anchorline.broker.alpaca import build_trading_client
    from anchorline.execution.broker import AlpacaBroker
    from anchorline.execution.executor import ExecConfig, Executor
    from anchorline.news.http import Fetcher
    from anchorline.risk.sectors import fetch_sector
    from anchorline.signals.market import AlpacaMarketData

    s = _settings("signals")
    sf = _session_factory(s)
    broker = AlpacaBroker(build_trading_client(s), attempts=s.http_retry_attempts)  # paper URL enforced inside
    fetcher = Fetcher(user_agent=s.edgar_user_agent, timeout=s.http_timeout_seconds, attempts=s.http_retry_attempts)
    md = AlpacaMarketData(s, fetcher)
    cfg = ExecConfig(dry_run=s.dry_run, kill_switch=s.kill_switch, trading_start_date=s.trading_start_date,
                     environment=s.environment)
    typer.echo(f"PAPER account. DRY_RUN={s.dry_run} KILL_SWITCH={s.kill_switch}")
    rep = Executor(sf, broker, cfg, quote=md.quote, sector_lookup=lambda cik: fetch_sector(fetcher, cik)).cycle()
    typer.echo("Counts: " + (", ".join(f"{k}={v}" for k, v in sorted(rep.counts.items())) or "none"))
    for e in rep.events:
        typer.echo(f"  - {e}")


@cli.command("configure-account")
def configure_account(
    apply: bool = typer.Option(False, "--apply", help="Actually change the paper account settings (asks nothing)."),
) -> None:
    """Show (and with --apply, set) no_shorting=true and max_margin_multiplier=1 on the PAPER account."""
    from anchorline.broker.alpaca import build_trading_client

    s = _settings("signals")
    c = build_trading_client(s)
    cfg = c.get_account_configurations()
    typer.echo(f"now: no_shorting={cfg.no_shorting} max_margin_multiplier={cfg.max_margin_multiplier}")
    if not apply:
        typer.echo("Read only. Re-run with --apply to set no_shorting=true, max_margin_multiplier=1.")
        return
    cfg.no_shorting, cfg.max_margin_multiplier = True, "1"
    new = c.set_account_configurations(cfg)
    typer.echo(f"set: no_shorting={new.no_shorting} max_margin_multiplier={new.max_margin_multiplier}")


@cli.command()
def policy() -> None:
    """Show the risk policy in force (version, origin, every limit)."""
    from anchorline.risk.policy import current

    s = _settings("ingest")
    with _session_factory(s)() as db:
        pol, pid = current(db)
    typer.echo(f"policy_versions.id={pid}")
    for k, v in pol.model_dump(mode="json").items():
        typer.echo(f"  {k} = {v}")


@cli.command()
def migrate() -> None:
    """Apply database migrations (needs DATABASE_URL, read/write, direct host)."""
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    # Repo root: the working directory (Docker WORKDIR /app) or, for an editable install, two levels up.
    root = Path.cwd() if (Path.cwd() / "alembic.ini").exists() else Path(__file__).resolve().parents[2]
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    command.upgrade(cfg, "head")
    typer.echo("Migrations applied.")


@cli.command()
def worker(interval: float = typer.Option(60.0, help="Heartbeat interval in seconds.")) -> None:
    """Run the always-on worker."""
    from anchorline.log import configure_logging
    from anchorline.scheduler.worker import run_worker

    s = _settings()
    configure_logging(s.log_level)
    run_worker(s, interval_seconds=interval)


def _session_factory(settings):
    from anchorline.db.engine import make_engine, make_session_factory

    return make_session_factory(make_engine(settings.sqlalchemy_url))


@cli.command()
def ingest(
    source: list[str] = typer.Option(None, "--source", help="Only this source key (repeatable)."),
    force: bool = typer.Option(False, help="Ignore each source's minimum polling interval."),
    sample: int = typer.Option(10, help="Print this many of the newest accepted items."),
) -> None:
    """Fetch news and filings once from every source and store them. Places no orders."""
    from anchorline.log import configure_logging
    from anchorline.news.ingest import run_ingest
    from anchorline.news.report import format_reports, format_sample

    s = _settings("ingest")
    configure_logging("WARNING")
    sf = _session_factory(s)
    reports = run_ingest(sf, s, only=source or None, force=force)
    typer.echo(format_reports(reports))
    if sample:
        typer.echo("")
        typer.echo(format_sample(sf, sample))
    raise typer.Exit(0 if all(r.status != "failed" for r in reports) else 1)


@cli.command()
def sources() -> None:
    """Show every source's trust score and health from the database."""
    from anchorline.news.report import format_sources

    s = _settings("ingest")
    typer.echo(format_sources(_session_factory(s)))


@cli.command("alpaca-check")
def alpaca_check(recheck: bool = typer.Option(True, help="Verify all stored 'unverified' tickers.")) -> None:
    """Read-only Alpaca verification: account, news endpoint, stored tickers. Places no orders."""
    from anchorline.log import configure_logging
    from anchorline.news.http import Fetcher
    from anchorline.ops.alpaca_check import account_summary, news_probe, recheck_tickers

    s = _settings("ingest")
    configure_logging("WARNING")
    if not s.has_alpaca_keys:
        typer.echo("ALPACA_API_KEY_ID / ALPACA_API_SECRET_KEY are not set.", err=True)
        raise typer.Exit(2)
    f = Fetcher(user_agent=s.edgar_user_agent, timeout=s.http_timeout_seconds, attempts=s.http_retry_attempts)
    typer.echo("account: " + account_summary(s))
    news = news_probe(s, f)
    typer.echo(f"news endpoint: {len(news)} articles")
    for n in news:
        typer.echo(f"  {n['created_at']} {n['symbols']} {str(n['headline'])[:80]}")
        typer.echo(f"    {n['url']}")
    if recheck:
        counts, eligible = recheck_tickers(_session_factory(s), s, f)
        typer.echo("ticker verdicts: " + ", ".join(f"{k}={v}" for k, v in counts.most_common()))
        typer.echo(f"eligible ({len(eligible)}): " + " ".join(eligible))
    typer.echo("Orders placed: 0.")


@cli.command("copy-db")
def copy_db(source: str = typer.Option(..., help="Source DB URL, e.g. sqlite:///anchorline-dev.db")) -> None:
    """Copy all rows from SOURCE into DATABASE_URL (must be migrated and empty). Verifies counts."""
    from anchorline.config import to_sqlalchemy_url
    from anchorline.db.engine import make_engine
    from anchorline.ops.copy_db import CopyRefused, copy_all

    s = _settings("ingest")
    try:
        result = copy_all(make_engine(to_sqlalchemy_url(source)), make_engine(s.sqlalchemy_url))
    except CopyRefused as e:
        typer.echo(f"Refused: {e}", err=True)
        raise typer.Exit(1)
    for c in result:
        typer.echo(f"{c.table:22} source={c.source:>6} target={c.target:>6} {'OK' if c.ok else 'MISMATCH'}")
    raise typer.Exit(0 if all(c.ok for c in result) else 1)


@cli.command("mail-check")
def mail_check(wait: float = typer.Option(90, help="Seconds to wait for the probe to arrive.")) -> None:
    """Email (Gmail or Resend): send a probe to the system address, read it back, show SPF/DKIM/DMARC verdicts."""
    from anchorline.log import configure_logging
    from anchorline.ops.mail_check import probe_round_trip, recent_received

    s = _settings("mail")
    configure_logging("WARNING")
    r = probe_round_trip(s, wait_seconds=wait)
    for k, v in r.items():
        typer.echo(f"{k}: {v}")
    typer.echo("recent received (metadata only):")
    for m in recent_received(s):
        typer.echo(f"  {m['created_at']}  from={m['from']}  subject={m['subject']!r}")
    raise typer.Exit(0 if r["received"] else 1)


@cli.command("inbox-sync")
def inbox_sync() -> None:
    """Store every received email once, with its sender-authentication verdict. Acts on nothing (M6)."""
    from anchorline.email.inbox import sync_inbox
    from anchorline.log import configure_logging

    s = _settings("mail")
    configure_logging("WARNING")
    r = sync_inbox(_session_factory(s), s)
    typer.echo(f"listed={r.listed} new={r.new} duplicate={r.duplicate} authenticated={r.authenticated} errors={r.errors}")


def main() -> None:
    try:
        cli()
    except PaperGuardError as e:
        typer.echo(str(e), err=True)
        sys.exit(3)


if __name__ == "__main__":
    main()
