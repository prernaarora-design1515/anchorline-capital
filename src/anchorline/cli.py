"""Command line: `anchorline doctor | migrate | worker | ingest | sources`."""

from __future__ import annotations

import sys

import typer

from anchorline.config import PaperGuardError

cli = typer.Typer(add_completion=False, no_args_is_help=True)


def _settings(kind: str = "worker"):
    from pydantic import ValidationError

    from anchorline.config import IngestSettings, WorkerSettings

    try:
        return IngestSettings() if kind == "ingest" else WorkerSettings()
    except ValidationError as e:
        # Do not echo input values: they may be secrets.
        msgs = []
        for err in e.errors(include_input=False, include_url=False):
            loc = ".".join(str(p) for p in err["loc"]).upper()
            msgs.append(f"  {loc}: {err['msg']}")
        typer.echo("Configuration error:\n" + "\n".join(msgs), err=True)
        raise typer.Exit(2)


@cli.command()
def doctor(skip_email: bool = typer.Option(False, help="Skip the Resend send-and-read round trip.")) -> None:
    """Check every external connection. Places no orders."""
    from anchorline.doctor import Deps, format_results, run_doctor
    from anchorline.log import configure_logging

    s = _settings()
    configure_logging("WARNING")
    results = run_doctor(s, Deps(skip={"email"} if skip_email else set()))
    typer.echo(format_results(results))
    raise typer.Exit(0 if all(r.ok for r in results) else 1)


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


def main() -> None:
    try:
        cli()
    except PaperGuardError as e:
        typer.echo(str(e), err=True)
        sys.exit(3)


if __name__ == "__main__":
    main()
