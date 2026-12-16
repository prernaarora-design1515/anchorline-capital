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

    from anchorline.ops.signals_live import run_live_signals
    from anchorline.signals.report import format_run

    s = _settings("signals")
    if s.llm_daily_budget_usd > 0:
        typer.echo("WARNING: LLM_DAILY_BUDGET_USD > 0 allows paid Gemini usage; the zero-spend policy expects 0.", err=True)
    sf = _session_factory(s)
    rep, guard, why = run_live_signals(sf, s, replay_hours=replay_hours)
    if not replay_hours and why:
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
def supervise(
    stall_after: float = typer.Option(300, help="Restart the worker if its heartbeat is older than this (seconds)."),
) -> None:
    """Watchdog: run the worker, restart it on exit or stall; email the system mailbox (not the squad) once per
    hour per reason. This is the PC backup; the primary worker runs on GitHub Actions."""
    import sys
    from pathlib import Path

    from anchorline.email.notify import notify_operator
    from anchorline.log import configure_logging
    from anchorline.scheduler.watchdog import supervise as run_supervise

    from anchorline.scheduler.worker import pilot_over

    if pilot_over():
        typer.echo("Pilot over: the PC backup worker no longer runs, so the free database can sleep.")
        raise typer.Exit(0)

    s = _settings()
    configure_logging(s.log_level)
    sf = _session_factory(s)

    def notify(key: str, subject: str, body: str) -> None:
        notify_operator(sf, s, key=key, subject=f"PC backup: {subject}", body=body, system_only=True)

    hb = Path("var") / "worker.heartbeat"
    raise typer.Exit(run_supervise([sys.executable, "-m", "anchorline.cli", "worker", "--standby"], heartbeat_file=hb,
                                   notify=notify, stall_after=stall_after))


@cli.command("job-runs")
def job_runs(hours: float = typer.Option(24, help="Show runs started in the last N hours.")) -> None:
    """What the scheduler did: every job run with its status, attempts and summary (times in UTC/IST/ET)."""
    import json
    from datetime import timedelta

    from anchorline.scheduler.loop import recent_runs
    from anchorline.timeutil import ensure_utc, fmt_triple, utcnow

    s = _settings("ingest")
    rows = recent_runs(_session_factory(s), utcnow() - timedelta(hours=hours))
    if not rows:
        typer.echo("No job runs in that period.")
    for r in rows:
        t = fmt_triple(ensure_utc(r.started_at))
        d = dict(r.details or {})
        summary = json.dumps({k: v for k, v in d.items() if k not in ("events",)}, default=str)[:300]
        typer.echo(f"{t['ist']} | {t['et']} | {r.job_name:<11} {r.status:<8} {r.run_key}  {summary}")
        if r.error:
            typer.echo(f"    error: {r.error[:300]}")


@cli.command("env-set")
def env_set(
    key: str = typer.Argument(..., help="Variable name, e.g. DATABASE_URL"),
    from_clipboard: bool = typer.Option(False, "--from-clipboard", help="Read the value from the clipboard."),
    env_file: str = typer.Option(".env", help="File to update."),
) -> None:
    """Write one secret into .env WITHOUT printing it (clipboard or hidden prompt). Backs up to .env.bak."""
    import getpass
    from pathlib import Path

    from anchorline.ops.envfile import clean_value, mask_url, read_clipboard, set_env_value, validate
    from anchorline.ops.readiness import GROUPS

    known = set(GROUPS)
    if known and key not in known:
        typer.echo(f"Unknown variable {key}. Known: {', '.join(sorted(known))}", err=True)
        raise typer.Exit(2)
    raw = read_clipboard() if from_clipboard else getpass.getpass(f"{key} (input hidden): ")
    value = clean_value(raw)
    if not value or any(ch in value for ch in ("\n", "\r", " ")):
        typer.echo("Nothing usable found (empty, or more than one line). Copy just the value and retry.", err=True)
        raise typer.Exit(2)
    problem = validate(key, value)
    shown = mask_url(value) if "://" in value else f"<{len(value)} characters>"
    if problem:
        typer.echo(f"Not written: {problem}. Value looked like: {shown}", err=True)
        raise typer.Exit(2)
    backup = set_env_value(Path(env_file), key, value)
    typer.echo(f"{key} written to {env_file} as {shown}" + (f" (previous file saved as {backup.name})" if backup else ""))


@cli.command("db-check")
def db_check_cmd(
    readonly: bool = typer.Option(False, help="Check DATABASE_URL_READONLY instead of DATABASE_URL."),
) -> None:
    """Connect to the configured database once and report facts that contain no secret."""
    from anchorline.ops.envfile import db_check, mask_url
    from anchorline.ops.readiness import load_values
    from pathlib import Path

    key = "DATABASE_URL_READONLY" if readonly else "DATABASE_URL"
    url = load_values(Path(".env")).get(key, "")
    if not url:
        typer.echo(f"{key} is not set.", err=True)
        raise typer.Exit(2)
    if url.startswith("sqlite"):
        typer.echo(f"{key} points at local SQLite, not Postgres.")
        raise typer.Exit(1)
    typer.echo(f"Connecting to {mask_url(url)} ...")
    try:
        info = db_check(url)
    except Exception as e:  # noqa: BLE001 - message may contain the host, never the password
        msg = str(e).replace(url, mask_url(url))
        typer.echo(f"FAILED: {type(e).__name__}: {msg[:300]}", err=True)
        raise typer.Exit(1)
    for k, v in info.items():
        typer.echo(f"  {k}: {v}")
    typer.echo("Connection OK.")


def _report_preview(demo: bool, hours: float, wrapup: bool):
    from anchorline.report.preview import demo_preview, live_preview

    kind = "wrapup" if wrapup else "daily"
    if demo:
        return demo_preview(kind)
    s = _settings("ingest")
    broker = None
    if s.alpaca_api_key_id and s.alpaca_api_secret_key:
        from anchorline.broker.alpaca import build_trading_client
        from anchorline.execution.broker import AlpacaBroker

        broker = AlpacaBroker(build_trading_client(s), attempts=s.http_retry_attempts)
    return live_preview(_session_factory(s), s, hours=hours, broker=broker, kind=kind)


@cli.command("report-preview")
def report_preview(
    demo: bool = typer.Option(False, help="Use the offline M3 demo (fake broker, one complete trade)."),
    hours: float = typer.Option(24, help="Live preview: cover the last N hours."),
    wrapup: bool = typer.Option(False, help="Render the final wrap-up layout."),
    out: str = typer.Option("", help="File to write (default var/report-preview[-demo].txt)."),
) -> None:
    """Show the daily report as it would be sent now. Writes nothing to the database, sends nothing."""
    from pathlib import Path

    p = _report_preview(demo, hours, wrapup)
    path = Path(out or f"var/report-preview{'-demo' if demo else ''}{'-wrapup' if wrapup else ''}.txt")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"Subject: {p.subject}\n\n{p.body}", encoding="utf-8")
    typer.echo(f"Subject: {p.subject}\n")
    typer.echo(p.body)
    typer.echo(f"[written to {path}; summary: {p.summary_source}{' - ' + p.note if p.note else ''}]")


@cli.command("report-send-test")
def report_send_test(
    demo: bool = typer.Option(False, help="Send the offline demo report instead of the live one."),
    hours: float = typer.Option(24, help="Live: cover the last N hours."),
    allow_squad: bool = typer.Option(False, help="Allow the squad address (not for M5 testing)."),
) -> None:
    """Send ONE sample report to REPORT_RECIPIENTS with [TEST] in the subject. No database writes."""
    from anchorline.report.preview import send_test

    p = _report_preview(demo, hours, False)
    ms = _settings("mail")
    try:
        to = send_test(ms, p, allow_squad=allow_squad)
    except ValueError as e:
        typer.echo(f"Not sent: {e}", err=True)
        raise typer.Exit(2)
    domains = sorted({a.rsplit("@", 1)[-1] for a in to})
    typer.echo(f"Sent '[TEST] {p.subject}' to {len(to)} recipient(s) at {', '.join(domains)}.")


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
def worker(interval: float = typer.Option(20.0, help="Seconds between loop checks."),
           standby: bool = typer.Option(False, "--standby/--primary",
                                        help="Standby: tick only when no runner has ticked recently.")) -> None:
    """Run the long-lived worker loop on the PAPER account (the PC). With --standby it is a hot standby
    for the GitHub Actions ticks: it ticks only when they have gone quiet, through the same lease."""
    from anchorline.log import configure_logging
    from anchorline.scheduler.worker import pilot_over, run_worker

    if pilot_over():
        typer.echo("Pilot over: the worker no longer runs, so the free database can sleep.")
        raise typer.Exit(0)
    s = _settings()
    configure_logging(s.log_level)
    run_worker(s, interval_seconds=interval, standby=standby)


@cli.command("mark-submitted")
def mark_submitted(on: str = typer.Argument(..., help="Date you submitted the form, YYYY-MM-DD (IST)."),
                   undo: bool = typer.Option(False, help="Go back to 'Ready for assessment'.")) -> None:
    """Switch the dashboard footer to 'Submitted for assessment' (stored in the database; no redeploy)."""
    from datetime import date

    from anchorline.db.models import Heartbeat
    from anchorline.timeutil import utcnow

    date.fromisoformat(on)  # validate
    s = _settings("ingest")
    with _session_factory(s)() as db:
        row = db.get(Heartbeat, "submission")
        if undo:
            if row is not None:
                db.delete(row)
        elif row is None:
            db.add(Heartbeat(component="submission", last_beat_at=utcnow(), details={"submitted_on": on}))
        else:
            row.last_beat_at, row.details = utcnow(), {"submitted_on": on}
        db.commit()
    typer.echo("Footer now shows: " + ("Ready for assessment" if undo else f"Submitted for assessment ({on})"))


@cli.command()
def tick(runner: str = typer.Option("manual", help="Who started this tick, e.g. github-actions or pc.")) -> None:
    """Run ONE tick and exit: all due work (ingest, inbox, exits/execute, snapshot, decisions, after-close,
    reports) under the database lease. Safe to start from anywhere; nothing runs twice."""
    from anchorline.log import configure_logging
    from anchorline.scheduler.worker import run_tick

    s = _settings()
    configure_logging(s.log_level)
    raise typer.Exit(run_tick(s, runner=runner))


@cli.command()
def loop(minutes: float = typer.Option(330, help="Keep ticking for this many minutes, then exit."),
         runner: str = typer.Option("github-actions", help="Runner name recorded with each tick.")) -> None:
    """Tick every 2 min in market phases (every 15 min overnight) for MINUTES, then exit. Used by the GitHub
    Actions workflow, which queues its own successor, so ticks never depend on GitHub's cron or on the PC."""
    from anchorline.log import configure_logging
    from anchorline.scheduler.worker import run_loop

    s = _settings()
    configure_logging(s.log_level)
    raise typer.Exit(run_loop(s, minutes=minutes, runner=runner))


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
    from anchorline.ops.copy_db import AlreadyCopied, CopyRefused, copy_all, counts

    s = _settings("ingest")
    if source.startswith("sqlite:///") and "mode=ro" not in source:  # never write to the source file
        source = f"sqlite:///file:{source[len('sqlite:///'):]}?mode=ro&uri=true"
    src, dst = make_engine(to_sqlalchemy_url(source)), make_engine(s.sqlalchemy_url)
    try:
        result = copy_all(src, dst)
    except AlreadyCopied as e:
        typer.echo(f"Already copied: {e}")
        result = counts(src, dst)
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
    from anchorline.email.inbox import keep_in_full, redacted_sender

    typer.echo("recent received (time and sender only; subjects shown only for the squad address or this probe):")
    for m in recent_received(s):
        mine = str(r.get("token") or "?") in str(m.get("subject") or "")
        shown = keep_in_full(str(m["from"])) or mine
        sender = str(m["from"]) if shown else redacted_sender(str(m["from"]))
        typer.echo(f"  {m['created_at']}  from={sender}" + (f"  subject={m['subject']!r}" if shown else ""))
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


@cli.command("instructions")
def instructions_cmd(send: bool = typer.Option(False, "--send", help="Also deliver queued replies to the squad address."),
                     use_model: bool = typer.Option(True, "--model/--no-model", help="Use Gemini to read instructions.")) -> None:
    """M6: act on stored squad mail (authenticated only). Replies are queued; sent only with --send."""
    from anchorline.instructions.process import process_inbox
    from anchorline.log import configure_logging

    s = _settings("mail")
    configure_logging("WARNING")
    sf = _session_factory(s)
    guard = llm = None
    if use_model and getattr(s, "gemini_api_key", None):
        from anchorline.signals.llm import GeminiClient
        from anchorline.signals.quota import QuotaGuard

        guard, llm = QuotaGuard(sf, s), GeminiClient(s.gemini_api_key.get_secret_value())
    hold = (lambda *a, **k: (_ for _ in ()).throw(RuntimeError("not sent: run with --send"))) if not send else None
    r = process_inbox(sf, s, guard=guard, llm=llm, send=hold, already_sent=(lambda *a: False) if not send else None)
    typer.echo(f"seen={r.seen} changes={r.changes} questions={r.questions} irrelevant={r.irrelevant} "
               f"not_authorised={r.not_authorised} stale={r.stale} deferred={r.deferred} replies={r.replies}")
    for e in r.events:
        typer.echo(f"  {e}")


@cli.command("policy-history")
def policy_history_cmd() -> None:
    """Every policy version: who changed what, when (UTC)."""
    from anchorline.instructions.process import policy_history

    s = _settings("ingest")
    for h in policy_history(_session_factory(s)):
        typer.echo(f"v{h['version']} {h['origin']:8} from {h['effective_from']}  {h['note'] or ''}")
        for k, (a, b) in (h["diff"] or {}).items():
            typer.echo(f"    {k}: {a} -> {b}")


@cli.command("trust-history")
def trust_history_cmd(source: str = typer.Option(None, help="Only this source key."),
                      learn: bool = typer.Option(False, "--learn", help="First learn from closed trades (no SPY lookup).")) -> None:
    """M7: every trust change, with the trade that caused it; then outcomes by event type."""
    from anchorline.learning.trust import outcomes_by_event, trust_history, update_trust

    s = _settings("ingest")
    sf = _session_factory(s)
    if learn:
        r = update_trust(sf)
        typer.echo(f"learned from {r.trades} trade(s), {r.updates} update(s)")
    with sf() as db:
        for h in trust_history(db, source):
            typer.echo(f"{h['at'][:16]} {h['source']:16} {h['before']:.3f} -> {h['after']:.3f}  {h['note']}")
        for g in outcomes_by_event(db):
            typer.echo(f"event {g['event_type']}: {g['trades']} trades, {g['right']} right, {g['wrong']} wrong, "
                       f"avg {g['avg_return']:+.2%} ({g['avg_excess']:+.2%} vs SPY)")


def main() -> None:
    try:
        cli()
    except PaperGuardError as e:
        typer.echo(str(e), err=True)
        sys.exit(3)



# ---------------------------------------------------------------------------------------------- M10 release
@cli.command("release-check")
def release_check(
    broker: bool = typer.Option(True, help="Also read the Alpaca account (read-only): equity, positions, orders."),
    grading: bool = typer.Option(True, help="Require the report to go only to the squad address."),
) -> None:
    """Pre-window release checks (paper URL, start date, dry run off, recipients, clean account). No orders."""
    from anchorline.ops.release import release_checks, upcoming_phases
    from anchorline.timeutil import fmt_triple, utcnow

    s = _settings("worker")
    acct = positions = orders = shorting = None
    sessions = []
    if broker:
        from datetime import timedelta

        from anchorline.broker.alpaca import build_trading_client
        from anchorline.execution.broker import AlpacaBroker

        b = AlpacaBroker(build_trading_client(s), attempts=s.http_retry_attempts)  # paper URL enforced inside
        a = b.account()
        acct = {"equity": a.equity, "cash": a.cash}
        positions, orders = len(b.positions()), len(b.open_orders())
        shorting = b.shorting_enabled()
        today = utcnow().date()
        sessions = b.sessions(today, today + timedelta(days=10))
    checks = release_checks(s, today=utcnow().date(), acct=acct, positions=positions, open_orders=orders,
                            grading=grading, shorting_enabled=shorting)
    for c in checks:
        typer.echo(f"[{'PASS' if c.ok else 'FAIL'}] {c.name}: {c.detail}")
    if sessions:
        typer.echo("Next scheduler phases (from Alpaca's calendar):")
        for name, t in upcoming_phases(sessions, utcnow()):
            f = fmt_triple(t)
            typer.echo(f"  {f['ist']}  |  {f['et']}  {name}")
    typer.echo("Orders placed: 0.")
    raise typer.Exit(0 if all(c.ok for c in checks) else 1)


@cli.command("reset-test-data")
def reset_test_data_cmd(
    apply: bool = typer.Option(False, "--apply", help="Actually delete. Without it, only shows what would go."),
    confirm: str = typer.Option("", help='Must be "RESET" together with --apply.'),
) -> None:
    """Before the window: delete test decisions/trades/orders/reports/etc., reset trust to the priors.
    Keeps sources, news, instruments and the inbound email log. Refuses on/after 14 Dec or while the worker runs."""
    from anchorline.ops.release import ResetRefused, reset_test_data

    s = _settings("ingest")
    if apply and confirm != "RESET":
        typer.echo('Refusing: pass --confirm RESET together with --apply.', err=True)
        raise typer.Exit(2)
    try:
        out = reset_test_data(_session_factory(s), apply=apply)
    except ResetRefused as e:
        typer.echo(f"Refused: {e}", err=True)
        raise typer.Exit(2)
    key = "deleted" if apply else "would_delete"
    for t, n in out[key].items():
        typer.echo(f"  {t:<22} {n}")
    for k, now_, prior in out["trust_reset"]:
        typer.echo(f"  trust {k}: {now_:.3f} -> {prior:.3f}")
    typer.echo("Applied." if out["applied"] else "Nothing changed (plan only). Add --apply --confirm RESET to do it.")


if __name__ == "__main__":
    main()
