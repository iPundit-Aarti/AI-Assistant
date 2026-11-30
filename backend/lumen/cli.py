"""The `lumen` command. Each command's body is filled in by a later task."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, NoReturn

import typer
from pydantic import ValidationError

from lumen.config import Settings, load_settings
from lumen.log import configure_logging
from lumen.plugins.registry import (
    PluginError,
    describe_plugins,
    load_plugins,
    plugin_setting_problems,
)

app = typer.Typer(
    name="lumen",
    help="Lumen: knowledge assistant platform.",
    no_args_is_help=True,
    add_completion=False,
)


@app.callback()
def main(
    ctx: typer.Context,
    config: Annotated[
        Path | None,
        typer.Option(
            help="Config file (default: $LUMEN_CONFIG, ~/.lumen/lumen.yaml, /etc/lumen/lumen.yaml)."
        ),
    ] = None,
) -> None:
    """Load settings and set up logging before any command runs."""
    try:
        ctx.obj = load_settings(config)
    except FileNotFoundError as error:
        typer.echo(f"Config error: {error}", err=True)
        raise typer.Exit(2) from None
    except ValidationError as error:
        # Field names and messages only: the values could be secrets.
        for problem in error.errors():
            where = ".".join(str(part) for part in problem["loc"])
            typer.echo(f"Config error: {where}: {problem['msg']}", err=True)
        raise typer.Exit(2) from None
    configure_logging()


def _not_built(command: str) -> NoReturn:
    typer.echo(f"`lumen {command}` is not built yet.", err=True)
    raise typer.Exit(1)


@app.command()
def init() -> None:
    """Create ~/.lumen: config, folders, embedded Postgres, master key, models."""
    _not_built("init")


@app.command()
def serve() -> None:
    """Start the web server and the background worker in one process."""
    _not_built("serve")


@app.command()
def worker() -> None:
    """Start only the background worker (ingestion and other jobs)."""
    _not_built("worker")


@app.command()
def migrate() -> None:
    """Bring the database up to date (Alembic migrations)."""
    _not_built("migrate")


@app.command()
def doctor(ctx: typer.Context) -> None:
    """Check the installation and show how to fix each problem."""
    settings: Settings = ctx.obj
    # Task 0.6 adds the other checks (Python, Postgres, key store, disk, models).
    try:
        load_plugins()
    except PluginError as error:
        typer.echo(f"FAIL plugins: {error}")
        raise typer.Exit(1) from None
    typer.echo("Registered plugins:")
    for line in describe_plugins():
        typer.echo(f"  {line}")
    problems = plugin_setting_problems(settings)
    for problem in problems:
        typer.echo(f"FAIL {problem} Fix: install the plugin or change the setting.")
    if problems:
        raise typer.Exit(1)
    typer.echo("OK   every plugin chosen in the settings is registered.")


@app.command()
def ingest() -> None:
    """Add files or folders to the knowledge base."""
    _not_built("ingest")


@app.command()
def search() -> None:
    """Search the knowledge base from the command line."""
    _not_built("search")


@app.command()
def keys() -> None:
    """Manage the master key and encryption keys."""
    _not_built("keys")


@app.command()
def backup() -> None:
    """Back up the database and the files folder."""
    _not_built("backup")


@app.command()
def restore() -> None:
    """Restore from a backup."""
    _not_built("restore")


@app.command("create-admin")
def create_admin() -> None:
    """Create an administrator account."""
    _not_built("create-admin")
