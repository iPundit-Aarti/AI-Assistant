"""The `lumen` command. Commands not built yet say so; later tasks fill them in."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Annotated, NoReturn

import typer
from pydantic import ValidationError

from lumen.config import Settings, find_config_file, load_settings
from lumen.log import configure_logging, redact_text, route_standard_logging

if TYPE_CHECKING:
    from lumen.ingest.intake import IngestReport

SHOW_SKIPPED = 10  # `lumen ingest` lists at most this many skipped files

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
        ctx.meta["config_file"] = config or find_config_file()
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


def _require_master_key(settings: Settings) -> None:
    """Refuse to start without a usable master key (task 1.3): encrypted data needs it."""
    from lumen.crypto.box import MasterKeyMissing, master_key  # noqa: PLC0415

    try:
        master_key(settings)
    except MasterKeyMissing as error:
        typer.echo(f"Cannot start: {error}", err=True)
        raise typer.Exit(2) from None


def _quiet_logging() -> None:
    """Commands a person runs and reads: only warnings and errors as log lines, so the
    command's own output stays readable (serve and worker keep INFO)."""
    configure_logging("WARNING")
    route_standard_logging("WARNING")


def _not_built(command: str) -> NoReturn:
    typer.echo(f"`lumen {command}` is not built yet.", err=True)
    raise typer.Exit(1)


@app.command()
def init(
    profile: Annotated[
        str, typer.Option(help="Size profile: small or standard (DESIGN §21.4).")
    ] = "small",
    database_url: Annotated[
        str | None,
        typer.Option(
            help="PostgreSQL 16+ with pgvector 0.8+ "
            "(default postgresql://lumen_app@localhost:5432/lumen)."
        ),
    ] = None,
    models_from: Annotated[
        Path | None,
        typer.Option(help="Copy the models from this folder instead of downloading them."),
    ] = None,
    skip_models: Annotated[bool, typer.Option(help="Don't download models now.")] = False,
    dev: Annotated[bool, typer.Option(help="Development set-up: master key in a file.")] = False,
    force: Annotated[
        bool, typer.Option(help="Replace an existing config (the master key is kept).")
    ] = False,
    home: Annotated[
        Path | None, typer.Option(help="Folder for config and data (default ~/.lumen).")
    ] = None,
    admin_url: Annotated[
        str | None,
        typer.Option(
            help="A Postgres superuser login "
            "(for example postgresql://postgres@localhost/postgres): "
            "Lumen creates its database and roles. The password is asked for, never stored."
        ),
    ] = None,
    database_name: Annotated[
        str, typer.Option(help="Name of the database --admin-url creates.")
    ] = "lumen",
) -> None:
    """Set up ~/.lumen: config, folders, master key, database connection, models."""
    from lumen import install  # noqa: PLC0415 (keeps `lumen --help` fast)

    try:
        install.initialise(
            home=home or install.default_home(),
            profile=profile,
            database_url=database_url,
            models_from=models_from,
            skip_models=skip_models,
            dev=dev,
            force=force,
            echo=typer.echo,
            admin_url=admin_url,
            database_name=database_name,
            ask_password=lambda: typer.prompt("Admin password", hide_input=True),
        )
    except install.InitError as error:
        typer.echo(f"lumen init: {error}", err=True)
        raise typer.Exit(error.exit_code) from None


@app.command()
def serve(
    ctx: typer.Context,
    reload: Annotated[
        bool, typer.Option(help="Restart when the code changes (development).")
    ] = False,
    worker: Annotated[
        bool,
        typer.Option(
            help="Also run the background worker in this process "
            "(--no-worker when `lumen worker` runs as its own service, as on a VM)."
        ),
    ] = True,
) -> None:
    """Start the web server and, unless --no-worker, the background worker in one process."""
    import os  # noqa: PLC0415

    import structlog  # noqa: PLC0415
    import uvicorn  # noqa: PLC0415

    from lumen.plugins.registry import load_plugins, plugin_setting_problems  # noqa: PLC0415

    settings: Settings = ctx.obj
    _require_master_key(settings)
    route_standard_logging()
    log = structlog.get_logger("lumen.serve")
    load_plugins()
    # Until the embedder and reranker plugins exist (task 1.7) this only warns.
    for problem in plugin_setting_problems(settings):
        log.warning("plugin_setting_problem", problem=problem)
    host, port = settings.server.host, settings.server.port
    log.info("serving", url=f"http://{host}:{port}")
    if reload:
        if ctx.meta.get("config_file"):
            os.environ["LUMEN_CONFIG"] = str(ctx.meta["config_file"])
        uvicorn.run(
            "lumen.app:app_from_environment",
            factory=True,
            reload=True,
            host=host,
            port=port,
            log_config=None,
        )
    else:
        from lumen.app import create_app  # noqa: PLC0415

        uvicorn.run(
            create_app(settings, start_worker=worker), host=host, port=port, log_config=None
        )


@app.command()
def worker(ctx: typer.Context) -> None:
    """Start only the background worker (ingestion and other jobs). Stop with Ctrl+C."""
    import asyncio  # noqa: PLC0415

    from lumen.jobs.worker import run_worker  # noqa: PLC0415

    _require_master_key(ctx.obj)
    route_standard_logging()
    try:
        asyncio.run(run_worker(ctx.obj, asyncio.Event()))
    except KeyboardInterrupt:
        typer.echo("Worker stopped.")


@app.command()
def migrate(
    ctx: typer.Context,
    down: Annotated[
        str | None,
        typer.Option(help="Go back to this revision instead (`base` = no tables)."),
    ] = None,
) -> None:
    """Bring the database up to date (Alembic migrations, as lumen_migrator)."""
    from lumen.db.migrate import migrate as run_migrations  # noqa: PLC0415
    from lumen.db.migrate import migrator_dsn  # noqa: PLC0415

    target = down or "head"
    try:
        run_migrations(migrator_dsn(ctx.obj), target, down=down is not None)
    except Exception as error:  # say what went wrong, without passwords
        typer.echo(f"lumen migrate: {redact_text(f'{type(error).__name__}: {error}')}", err=True)
        raise typer.Exit(1) from None
    typer.echo(f"Database is at {'revision ' + target if down else 'the newest revision'}.")
    if down is None:
        _warn_about_rls_bypass(ctx.obj)


def _warn_about_rls_bypass(settings: Settings) -> None:
    """Row-level security (task 4.3) needs worker and admin logins that bypass it."""
    import asyncio  # noqa: PLC0415

    from lumen.db.health import logins_without_rls_bypass  # noqa: PLC0415
    from lumen.doctor import RLS_FIX  # noqa: PLC0415

    problems = asyncio.run(logins_without_rls_bypass(settings))
    if problems:
        typer.echo(
            f"Warning: {' and '.join(problems)} can't bypass row-level security, so "
            f"background jobs or admin screens will see no documents. {RLS_FIX}",
            err=True,
        )


@app.command()
def doctor(ctx: typer.Context) -> None:
    """Check the installation and show how to fix each problem."""
    from lumen.doctor import run_checks  # noqa: PLC0415

    checks = run_checks(ctx.obj, ctx.meta.get("config_file"))
    width = max(len(check.name) for check in checks)
    for check in checks:
        typer.echo(f"{check.status.upper():<5} {check.name:<{width}}  {check.detail}")
        if check.fix and check.status in ("fail", "warn"):
            typer.echo(f"{'':<5} {'':<{width}}  Fix: {check.fix}")
    failed = sum(check.status == "fail" for check in checks)
    typer.echo(f"\n{failed} problem(s) to fix." if failed else "\nAll checks passed.")
    if failed:
        raise typer.Exit(1)


@app.command()
def ingest(
    ctx: typer.Context,
    paths: Annotated[list[Path], typer.Argument(help="Files, folders or ZIP files.", exists=True)],
    source: Annotated[
        str, typer.Option(help="Upload source to add them to (created if missing).")
    ] = "Uploads",
    access: Annotated[
        list[str] | None,
        typer.Option(
            help="Who may read a NEW source's documents, like role:finance "
            "(repeat or separate with commas; default everyone)."
        ),
    ] = None,
) -> None:
    """Add files or folders to the knowledge base: each file is stored encrypted and
    queued for processing."""
    import asyncio  # noqa: PLC0415

    import asyncpg  # noqa: PLC0415

    from lumen.access.principals import PrincipalError, parse_principals  # noqa: PLC0415
    from lumen.ingest.intake import SourceAccessConflict  # noqa: PLC0415

    settings: Settings = ctx.obj
    try:
        principals = parse_principals(access) if access else None
    except PrincipalError as error:
        typer.echo(f"lumen ingest: {error}", err=True)
        raise typer.Exit(2) from None
    _require_master_key(settings)
    _quiet_logging()
    try:
        report = asyncio.run(_ingest(settings, paths, source, principals))
    except SourceAccessConflict as error:
        typer.echo(f"lumen ingest: {error}", err=True)
        raise typer.Exit(2) from None
    except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError) as error:
        # Type and redacted message only: never a password from the connection string.
        typer.echo(f"lumen ingest: {redact_text(f'{type(error).__name__}: {error}')}", err=True)
        raise typer.Exit(1) from None

    state = "created" if report.source_created else "existing"
    typer.echo(f"Source {source!r} ({state}; access: {', '.join(report.source_access)})")
    count = len(report.queued)
    typer.echo(f"Queued {count} file{'' if count == 1 else 's'} for processing.")
    if report.queued:
        typer.echo(
            "They are processed in the background by `lumen worker` (or `lumen serve`); "
            "follow them with `lumen documents`."
        )
    unsupported = [item for item in report.skipped if not item.error]
    if unsupported:
        typer.echo(f"Skipped {len(unsupported)} files that are not documents:")
        for item in unsupported[:SHOW_SKIPPED]:
            typer.echo(f"  {item.external_id}: {item.reason}")
        if len(unsupported) > SHOW_SKIPPED:
            typer.echo(f"  ... and {len(unsupported) - SHOW_SKIPPED} more")
    if report.rejected:
        typer.echo(f"Rejected {len(report.rejected)} file(s):", err=True)
        for item in report.rejected:
            typer.echo(f"  {item.external_id}: {item.reason}", err=True)
        raise typer.Exit(1)


async def _ingest(
    settings: Settings, paths: list[Path], source: str, access: list[str] | None
) -> IngestReport:
    import asyncpg  # noqa: PLC0415

    from lumen.connectors.base import ConnectorContext  # noqa: PLC0415
    from lumen.crypto.box import load_box  # noqa: PLC0415
    from lumen.db.health import dsn_for  # noqa: PLC0415
    from lumen.ingest.intake import IngestReport, ingest, upload_source  # noqa: PLC0415
    from lumen.plugins.registry import load_plugins, make_connector  # noqa: PLC0415
    from lumen.storage import FileStore  # noqa: PLC0415

    load_plugins()
    # The worker's login: ingestion writes documents of every access (DESIGN §5.6).
    conn = await asyncpg.connect(dsn_for(settings.database.worker_url, settings))
    try:
        source_id, created, source_access = await upload_source(conn, source, access)
        store = FileStore(settings.storage.files_path, await load_box(conn, settings))
        connector = make_connector(
            "upload",
            {"paths": [str(path.resolve()) for path in paths]},
            {},
            ConnectorContext(settings=settings, connector_id=source_id),
        )
        report = IngestReport(source_id, created, source_access)
        return await ingest(conn, connector, source_id, store, report)
    finally:
        await conn.close()


def _database_error(command: str, error: Exception) -> NoReturn:
    """Say why the database could not be used, without passwords."""
    typer.echo(f"lumen {command}: {redact_text(f'{type(error).__name__}: {error}')}", err=True)
    raise typer.Exit(1)


@app.command()
def sources(ctx: typer.Context) -> None:
    """List the sources with how many documents each has in every status."""
    import asyncio  # noqa: PLC0415

    import asyncpg  # noqa: PLC0415

    from lumen.ingest.status import list_sources  # noqa: PLC0415

    _quiet_logging()
    try:
        rows = asyncio.run(list_sources(ctx.obj))
    except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError) as error:
        _database_error("sources", error)
    if not rows:
        typer.echo("No sources yet. Add files with `lumen ingest <folder>`.")
        return
    for row in rows:
        counts = ", ".join(f"{status} {count}" for status, count in row.counts.items()) or "empty"
        access = ", ".join(row.default_access) or "(nobody)"
        typer.echo(f"{row.name}  [{row.type}]  access: {access}  documents: {counts}")


documents_app = typer.Typer(
    help="List documents with their status, or delete them.", no_args_is_help=False
)
app.add_typer(documents_app, name="documents")


@documents_app.callback(invoke_without_command=True)
def documents(
    ctx: typer.Context,
    source: Annotated[str | None, typer.Option(help="Only this source.")] = None,
    status: Annotated[
        str | None,
        typer.Option(help="Only this status: queued, processing, indexed, held, failed, deleted."),
    ] = None,
    limit: Annotated[int, typer.Option(help="Show at most this many (newest first).")] = 100,
) -> None:
    """List documents: status, personal-data check, chunks, title and any error."""
    if ctx.invoked_subcommand is not None:
        return
    import asyncio  # noqa: PLC0415

    from lumen.ingest.status import STATUS_ORDER  # noqa: PLC0415

    if status is not None and status not in STATUS_ORDER:
        typer.echo(
            f"lumen documents: unknown status {status!r}. Use one of: {', '.join(STATUS_ORDER)}.",
            err=True,
        )
        raise typer.Exit(2)
    _quiet_logging()

    import asyncpg  # noqa: PLC0415

    from lumen.ingest.status import UnknownSource, list_documents  # noqa: PLC0415

    try:
        rows = asyncio.run(list_documents(ctx.obj, source, status, limit))
    except UnknownSource as error:
        typer.echo(f"lumen documents: {error}", err=True)
        raise typer.Exit(2) from None
    except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError) as error:
        _database_error("documents", error)
    if not rows:
        typer.echo("No documents.")
        return
    for row in rows:
        typer.echo(
            f"{row.id}  {row.status:<10} pii:{row.pii_status:<8} chunks:{row.chunks:<4} "
            f"{row.source} / {row.external_id}"
        )
        if row.error:
            typer.echo(f"    {row.error}")


@documents_app.command("delete")
def delete_documents(
    ctx: typer.Context,
    ids: Annotated[list[str], typer.Argument(help="Document IDs (from `lumen documents`).")],
) -> None:
    """Delete documents: their chunks go at once, the stored originals after 7 days."""
    import asyncio  # noqa: PLC0415
    import uuid  # noqa: PLC0415

    import asyncpg  # noqa: PLC0415

    from lumen.ingest.status import delete_documents as delete  # noqa: PLC0415

    try:
        document_ids = [uuid.UUID(value) for value in ids]
    except ValueError:
        typer.echo(
            "lumen documents delete: give document IDs as shown by `lumen documents`", err=True
        )
        raise typer.Exit(2) from None
    _quiet_logging()
    try:
        deleted, missing = asyncio.run(delete(ctx.obj, document_ids))
    except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError) as error:
        _database_error("documents delete", error)
    typer.echo(f"Deleted {len(deleted)} document(s).")
    if missing:
        typer.echo(f"Not found or already deleted: {', '.join(map(str, missing))}", err=True)
        raise typer.Exit(1)


@app.command()
def search(
    ctx: typer.Context,
    question: Annotated[str, typer.Argument(help="What to look for.")],
    as_: Annotated[
        str,
        typer.Option(
            "--as",
            help="Search as someone with these principals, comma-separated "
            "(default: everyone, what any signed-in user may read).",
        ),
    ] = "everyone",
    explain: Annotated[
        bool, typer.Option(help="Show scores and why each result was visible.")
    ] = False,
) -> None:
    """Search the knowledge base from the command line."""
    import asyncio  # noqa: PLC0415

    import asyncpg  # noqa: PLC0415

    from lumen.access.principals import PrincipalError, parse_principals  # noqa: PLC0415
    from lumen.search.query import search as run_search  # noqa: PLC0415

    settings: Settings = ctx.obj
    try:
        principals = parse_principals([as_])
    except PrincipalError as error:
        typer.echo(f"lumen search: {error}", err=True)
        raise typer.Exit(2) from None
    _quiet_logging()
    try:
        results = asyncio.run(run_search(settings, question, principals))
    except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError) as error:
        _database_error("search", error)
    if not results:
        typer.echo(f"No results visible to {', '.join(principals)}.")
        return
    for number, result in enumerate(results, start=1):
        hit, score = result.ranked.hit, result.ranked.rerank_score
        shown = f"{score:.2f}" if score is not None else f"{hit.score:.4f}"
        place = " > ".join(part for part in (hit.title, hit.heading) if part)
        page = f"  (page {hit.page})" if hit.page else ""
        typer.echo(f"{number}. [{shown}] {place}{page}")
        text = " ".join(hit.text.split())
        typer.echo(f"   {text[:300]}{'...' if len(text) > 300 else ''}")
        if explain:
            ranks = ", ".join(
                f"{name} #{rank}"
                for name, rank in (("vector", hit.vector_rank), ("keyword", hit.keyword_rank))
                if rank is not None
            )
            rerank = f"rerank {score:.3f}" if score is not None else "rerank off"
            typer.echo(f"   source: {hit.external_id}")
            typer.echo(f"   scores: RRF {hit.score:.4f} ({ranks}); {rerank}")
            typer.echo(
                f"   visible because: {', '.join(result.visible_because)} "
                f"(document access: {', '.join(hit.access)}; access from: {result.access_from})"
            )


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
def create_admin(
    ctx: typer.Context,
    email: Annotated[str, typer.Option(prompt=True, help="The admin's email address.")],
    name: Annotated[str | None, typer.Option(help="Display name.")] = None,
    reset: Annotated[
        bool,
        typer.Option(help="The account exists: set a new password and make it an admin."),
    ] = False,
) -> None:
    """Create an administrator who signs in with email and password (asked twice, hidden)."""
    import asyncio  # noqa: PLC0415

    import asyncpg  # noqa: PLC0415

    from lumen.auth.admins import AdminExists  # noqa: PLC0415
    from lumen.auth.admins import create_admin as create  # noqa: PLC0415
    from lumen.auth.passwords import check_new_password  # noqa: PLC0415
    from lumen.db.health import dsn_for  # noqa: PLC0415

    settings: Settings = ctx.obj
    password = typer.prompt("Password", hide_input=True, confirmation_prompt=True)
    try:
        check_new_password(password)
    except ValueError as error:
        typer.echo(f"lumen create-admin: {error}", err=True)
        raise typer.Exit(2) from None
    _quiet_logging()

    async def run() -> bool:
        # lumen_admin: writes accounts, outside any person's session (DESIGN §5.6).
        conn = await asyncpg.connect(dsn_for(settings.database.admin_url, settings))
        try:
            _, created = await create(conn, email, password, name, reset=reset)
            return created
        finally:
            await conn.close()

    try:
        created = asyncio.run(run())
    except AdminExists as error:
        typer.echo(f"lumen create-admin: {error}", err=True)
        raise typer.Exit(1) from None
    except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError) as error:
        _database_error("create-admin", error)
    if created:
        typer.echo(f"Admin {email} created. Sign in at {settings.server.public_url}")
    else:
        typer.echo(f"Admin {email}: password reset; earlier sessions were signed out.")


if __name__ == "__main__":
    app()
