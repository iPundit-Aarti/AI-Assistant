"""`lumen init`: set up ~/.lumen on this machine (task 0.6, DESIGN §21.1, ADR 0001).

Creates the config file with the chosen size profile (DESIGN §21.4), the files and
models folders, the master key (OS key store, or a key file with a loud warning),
stores a database password in the same place (never in the YAML), and downloads the
default models or copies them from a folder (the offline bundle uses that).

ADR 0001 (D3): there is no embedded Postgres; init points at an existing PostgreSQL
16+ with pgvector 0.8 or later (`--database-url`).
"""

from __future__ import annotations

import asyncio
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

import asyncpg
import yaml

from lumen.config import Settings, load_settings
from lumen.crypto import secrets
from lumen.db.health import database_status
from lumen.db.setup import (
    ROLES,
    check_database_name,
    create_database_and_roles,
    password_secret,
    role_urls,
)
from lumen.errors import LumenError
from lumen.log import redact_text

# DESIGN §21.4, with ADR 0001 (D2: no reranker on CPU, D4: small profile measured).
PROFILES: dict[str, dict[str, dict[str, Any]]] = {
    "small": {
        "jobs": {"process_document_workers": 2},
        "models": {"cpu_threads": 4},
        "search": {"reranker": "none", "rerank_top": 15},
    },
    "standard": {
        "jobs": {"process_document_workers": 6},
        "models": {"cpu_threads": 8},
        "search": {"reranker": "none", "rerank_top": 20},
    },
}
POSTGRES_SHARED_BUFFERS = {"small": "4GB", "standard": "8GB"}
DEFAULT_DATABASE_URL = "postgresql://lumen_app@localhost:5432/lumen"

Echo = Callable[[str], None]


class InitError(LumenError):
    """`lumen init` can't continue; the message says why and what to do."""

    code = "init_error"
    exit_code = 1


class InitUsageError(InitError):
    """A wrong option value."""

    exit_code = 2


def default_home() -> Path:
    """~/.lumen"""
    return Path.home() / ".lumen"


def normalise_database_url(url: str) -> str:
    """postgres:// or postgresql:// -> postgresql+asyncpg://"""
    scheme, separator, rest = url.partition("://")
    if not separator or scheme not in ("postgres", "postgresql", "postgresql+asyncpg"):
        raise InitUsageError(
            "--database-url must start with postgresql:// "
            "(PostgreSQL 16 or later with pgvector 0.8 or later)"
        )
    return f"postgresql+asyncpg://{rest}"


def split_password(url: str) -> tuple[str, str | None]:
    """(the URL without its password, the password or None)."""
    parts = urlsplit(url)
    if parts.password is None:
        return url, None
    host = parts.netloc.rsplit("@", 1)[1]
    netloc = f"{parts.username}@{host}" if parts.username else host
    return urlunsplit(parts._replace(netloc=netloc)), parts.password


def models_to_download(embedding_model: str, reranker: str, reranker_model: str) -> list[str]:
    """Hugging Face models the settings need (no reranker model when reranking is off)."""
    return [embedding_model] + ([reranker_model] if reranker != "none" else [])


def download_hf_model(repo: str, folder: Path) -> None:
    """Download one Hugging Face model into `folder` (Hugging Face cache layout)."""
    from huggingface_hub import snapshot_download  # noqa: PLC0415 (only when downloading)

    snapshot_download(repo_id=repo, cache_dir=str(folder))


def download_docling_models(folder: Path) -> None:
    """Docling's layout, table and RapidOCR models (not its formula or vision extras)."""
    from docling.utils.model_downloader import download_models  # noqa: PLC0415

    download_models(
        output_dir=folder, progress=True, with_code_formula=False, with_picture_classifier=False
    )


async def admin_login_works(admin_dsn: str) -> bool:
    """True if the admin login connects as it is (password in the URL or in pgpass.conf)."""
    try:
        conn = await asyncpg.connect(admin_dsn, timeout=10)
    except (asyncpg.InvalidAuthorizationSpecificationError, asyncpg.InterfaceError):
        return False
    await conn.close()
    return True


def migrate_up(settings: Settings) -> None:
    """Run the migrations as lumen_migrator (task 1.1)."""
    from lumen.db.migrate import migrate, migrator_dsn  # noqa: PLC0415 (Alembic is slow to import)

    migrate(migrator_dsn(settings), "head")


def _with_password(dsn: str, password: str) -> str:
    parts = urlsplit(dsn)
    host = parts.netloc.rsplit("@", 1)[-1]
    user = parts.username or "postgres"
    return urlunsplit(parts._replace(netloc=f"{quote(user)}:{quote(password, safe='')}@{host}"))


def _create_database(
    admin_url: str,
    database: str,
    provider: str,
    secrets_path: Path,
    ask_password: Callable[[], str] | None,
    echo: Echo,
) -> dict[str, str]:
    """Create the database and the four roles with the superuser login; return the config URLs.
    The admin password is used here only and never stored."""
    admin_dsn = normalise_database_url(admin_url).replace(
        "postgresql+asyncpg://", "postgresql://", 1
    )
    if urlsplit(admin_dsn).password is None and not asyncio.run(admin_login_works(admin_dsn)):
        if ask_password is None:
            raise InitError("The admin login needs a password (or put it in pgpass.conf).")
        admin_dsn = _with_password(admin_dsn, ask_password())
    passwords: dict[str, str | None] = {}
    for role in ROLES:
        name = password_secret(role)
        existing = secrets.load_secret(name, provider, secrets_path)
        passwords[role] = existing or secrets.new_master_key()
        if not existing:
            secrets.save_secret(
                name, passwords[role] or "", secrets_path, use_keyring=provider == "keyring"
            )
    try:
        asyncio.run(create_database_and_roles(admin_dsn, database, passwords))
    except Exception as error:  # connection, permission or SQL problems: say which, no secrets
        raise InitError(
            f"Could not set up the database: {redact_text(f'{type(error).__name__}: {error}')}"
        ) from None
    where = "OS key store" if provider == "keyring" else "key file folder"
    echo(
        f"Database: {database!r} with roles {', '.join(ROLES)} is ready (passwords in the {where})."
    )
    return role_urls(admin_dsn, database)


def _setup_secrets(home: Path, dev: bool, echo: Echo) -> str:
    """Create (or keep) the master key; return the key provider: "keyring" or "file"."""
    secrets_path = home / "secrets"
    if dev:
        if not (secrets_path / secrets.MASTER_KEY).is_file():
            secrets.save_secret(
                secrets.MASTER_KEY, secrets.new_master_key(), secrets_path, use_keyring=False
            )
        echo(f"Master key: development key file in {secrets_path} (for development only).")
        return "file"
    if secrets.keyring_works():
        import keyring  # noqa: PLC0415

        if keyring.get_password(secrets.SERVICE, secrets.MASTER_KEY):
            echo("Master key: kept the existing one in the OS key store.")
            return "keyring"
        if (
            secrets.save_secret(
                secrets.MASTER_KEY, secrets.new_master_key(), secrets_path, use_keyring=True
            )
            == "keyring"
        ):
            echo("Master key: created and stored in the OS key store.")
            return "keyring"
    if not (secrets_path / secrets.MASTER_KEY).is_file():
        secrets.save_secret(
            secrets.MASTER_KEY, secrets.new_master_key(), secrets_path, use_keyring=False
        )
    echo("")
    echo("WARNING: no OS key store is available on this machine, so the master key is in a")
    echo(f"WARNING: key file: {secrets_path / secrets.MASTER_KEY}")
    echo("WARNING: anyone who can read that file can decrypt Lumen's stored secrets.")
    echo("WARNING: keep it readable only by you, and back it up somewhere safe.")
    echo("")
    return "file"


def _install_models(
    models: Path, settings_models: list[str], source: Path | None, skip: bool, echo: Echo
) -> None:
    if source is not None:
        shutil.copytree(source, models, dirs_exist_ok=True)
        echo(f"Models: copied from {source}.")
        return
    if skip:
        echo(
            "Models: skipped (--skip-models). They download on first use, "
            "or run `lumen init --force` later."
        )
        return
    for repo in settings_models:
        echo(f"Models: downloading {repo} ...")
        try:
            download_hf_model(repo, models / "hf")
        except Exception as error:  # no internet, for example: say so and carry on
            echo(
                f"WARNING: could not download {repo} ({type(error).__name__}). "
                "Run `lumen init --force` later."
            )
    echo("Models: downloading Docling's layout, table and OCR models ...")
    try:
        download_docling_models(models / "docling")
    except Exception as error:
        echo(f"WARNING: could not download Docling's models ({type(error).__name__}).")


def initialise(
    *,
    home: Path,
    profile: str,
    database_url: str | None,
    models_from: Path | None,
    skip_models: bool,
    dev: bool,
    force: bool,
    echo: Echo,
    admin_url: str | None = None,
    database_name: str = "lumen",
    ask_password: Callable[[], str] | None = None,
) -> Path:
    """Set up `home`; return the config file. Raises InitError with a fix in the message."""
    if profile not in PROFILES:
        raise InitUsageError(f"--profile must be one of: {', '.join(PROFILES)}")
    config_file = home / "lumen.yaml"
    if config_file.exists() and not force:
        raise InitError(
            f"{config_file} already exists. Use --force to replace it (the master key is kept)."
        )
    if models_from is not None and not models_from.is_dir():
        raise InitUsageError(f"--models-from: {models_from} is not a folder")
    if admin_url and database_url:
        raise InitUsageError(
            "Use --admin-url (Lumen creates its database and roles) or --database-url "
            "(an existing database), not both."
        )
    if admin_url:
        check_database_name(database_name)
    url, password = split_password(normalise_database_url(database_url or DEFAULT_DATABASE_URL))

    files, models, secrets_path = home / "files", home / "models", home / "secrets"
    for folder in (home, files, models):
        folder.mkdir(parents=True, exist_ok=True)
    provider = _setup_secrets(home, dev, echo)
    database: dict[str, str] = {
        "url": url,
        "worker_url": url,
        "admin_url": url,
        "migrator_url": url,
    }
    if admin_url:
        database = _create_database(
            admin_url, database_name, provider, secrets_path, ask_password, echo
        )
    elif password:
        where = secrets.save_secret(
            secrets.DATABASE_PASSWORD, password, secrets_path, use_keyring=provider == "keyring"
        )
        echo(
            f"Database password: stored in the "
            f"{'OS key store' if where == 'keyring' else 'key file folder'}, not in the config."
        )

    chosen = PROFILES[profile]
    config: dict[str, Any] = {
        "database": database,
        "storage": {"files_path": str(files)},
        "security": {"key_provider": provider, "secrets_path": str(secrets_path)},
        "search": dict(chosen["search"]),
        "models": {"cache_path": str(models), **chosen["models"]},
        "jobs": dict(chosen["jobs"]),
    }
    header = (
        f"# Lumen settings, written by `lumen init --profile {profile}` (DESIGN §22).\n"
        "# Secrets are not stored here.\n"
    )
    config_file.write_text(header + yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    echo(f"Config: {config_file} (profile {profile}).")

    settings = load_settings(config_file)
    wanted = models_to_download(
        settings.search.embedding_model, settings.search.reranker, settings.search.reranker_model
    )
    _install_models(models, wanted, models_from, skip_models, echo)

    if admin_url:
        try:
            migrate_up(settings)
        except Exception as error:
            raise InitError(
                f"Migrations failed: {redact_text(f'{type(error).__name__}: {error}')}"
            ) from None
        echo("Database: tables created (migrations applied).")
    status = asyncio.run(database_status(settings))
    echo(f"Database: {status.summary if status.reachable else 'not reachable yet'}.")
    _next_steps(home, config_file, profile, status.summary == "ok", echo)
    return config_file


def _next_steps(home: Path, config_file: Path, profile: str, database_ok: bool, echo: Echo) -> None:
    echo("")
    echo("Next steps:")
    step = 1
    if not database_ok:
        echo(
            f"  {step}. Install PostgreSQL 16 or later with pgvector 0.8 or later, "
            "create the database,"
        )
        echo(
            "     run `CREATE EXTENSION vector;` in it, then `lumen init --force --database-url postgresql://...`."
        )
        echo(
            f"     Suggested Postgres setting for this profile: "
            f"shared_buffers = {POSTGRES_SHARED_BUFFERS[profile]}."
        )
        step += 1
    if home != default_home():
        echo(
            f"  {step}. Point Lumen at this config: "
            f"set LUMEN_CONFIG={config_file} (or use --config)."
        )
        step += 1
    echo(f"  {step}. Check the set-up:  lumen doctor")
    echo(f"  {step + 1}. Create the first admin: lumen create-admin --email you@example.com")
    echo(f"  {step + 2}. Start Lumen:        lumen serve   (then open http://127.0.0.1:8600)")
