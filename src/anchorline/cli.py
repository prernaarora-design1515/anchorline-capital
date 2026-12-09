"""Command line: `anchorline doctor | migrate | worker`."""

from __future__ import annotations

import sys

import typer

from anchorline.config import PaperGuardError

cli = typer.Typer(add_completion=False, no_args_is_help=True)


def _settings():
    from pydantic import ValidationError

    from anchorline.config import WorkerSettings

    try:
        return WorkerSettings()
    except ValidationError as e:
        # Do not echo input values: they may be secrets.
        msgs = []
        for err in e.errors(include_input=False, include_url=False):
            loc = ".".join(str(p) for p in err["loc"]).upper()
            msgs.append(f"  {loc}: {err['msg']}")
        typer.echo("Configuration error:\n" + "\n".join(msgs), err=True)
        raise typer.Exit(2)


@cli.command()
def doctor(skip_email: bool = typer.Option(False, help="Skip the SMTP/IMAP round trip.")) -> None:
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


def main() -> None:
    try:
        cli()
    except PaperGuardError as e:
        typer.echo(str(e), err=True)
        sys.exit(3)


if __name__ == "__main__":
    main()
