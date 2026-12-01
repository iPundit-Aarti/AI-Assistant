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
from urllib.parse import urlsplit, urlunsplit

import yaml

from lumen.config import load_settings
from lumen.crypto import secrets
from lumen.db.health import database_status
from lumen.errors import LumenError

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
    url, password = split_password(normalise_database_url(database_url or DEFAULT_DATABASE_URL))

    files, models, secrets_path = home / "files", home / "models", home / "secrets"
    for folder in (home, files, models):
        folder.mkdir(parents=True, exist_ok=True)
    provider = _setup_secrets(home, dev, echo)
    if password:
        where = secrets.save_secret(
            secrets.DATABASE_PASSWORD, password, secrets_path, use_keyring=provider == "keyring"
        )
        echo(
            f"Database password: stored in the "
            f"{'OS key store' if where == 'keyring' else 'key file folder'}, not in the config."
        )

    chosen = PROFILES[profile]
    config: dict[str, Any] = {
        "database": {"url": url, "worker_url": url, "admin_url": url},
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
    echo(f"  {step + 1}. Start Lumen:        lumen serve   (then open http://127.0.0.1:8600)")
