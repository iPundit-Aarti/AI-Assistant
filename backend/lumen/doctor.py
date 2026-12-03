"""`lumen doctor`: check the installation and say how to fix each problem (DESIGN §21.1).

Checks: Python, the config file, Postgres and pgvector (ADR 0001: 0.8 or later), that
the worker and admin logins can bypass row-level security (task 4.3), the key store,
disk space, the downloaded models, the spaCy model, the plugins chosen in the settings,
Ollama (optional) and the AI model providers.
"""

from __future__ import annotations

import asyncio
import importlib.util
import shutil
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from lumen.config import Settings
from lumen.crypto.secrets import MASTER_KEY, read_secret
from lumen.db.health import DatabaseStatus, database_status, logins_without_rls_bypass
from lumen.plugins.registry import (
    PluginError,
    describe_plugins,
    load_plugins,
    plugin_setting_problems,
)

Status = Literal["ok", "warn", "fail", "skip"]
GB = 1024**3


@dataclass(frozen=True)
class Check:
    """One line of the doctor's report."""

    name: str
    status: Status
    detail: str
    fix: str = ""


def python_check() -> Check:
    version = ".".join(str(part) for part in sys.version_info[:3])
    if sys.version_info[:2] == (3, 12):
        return Check("Python", "ok", version)
    return Check(
        "Python", "fail", version, "Install Python 3.12 (uv does this: `uv python install 3.12`)."
    )


def config_check(config_file: Path | None) -> Check:
    if config_file is not None and config_file.is_file():
        return Check("Config file", "ok", str(config_file))
    return Check("Config file", "warn", "none found; using defaults", "Run `lumen init`.")


def database_checks(status: DatabaseStatus) -> list[Check]:
    """The Postgres and pgvector lines."""
    if not status.reachable:
        return [
            Check("Postgres", "fail", f"not reachable: {status.error}",
                  "Start PostgreSQL 16+, or point Lumen at it: `lumen init --force --database-url postgresql://...`."),
            Check("pgvector", "skip", "Postgres is not reachable"),
        ]  # fmt: skip
    postgres = Check("Postgres", "ok", f"version {status.postgres_version}")
    if status.pgvector_ok:
        return [postgres, Check("pgvector", "ok", f"version {status.pgvector_version}")]
    if status.pgvector_version:
        detail = f"version {status.pgvector_version} is too old (needs 0.8 or later, ADR 0001)"
        fix = "Upgrade pgvector to 0.8 or later, then run `ALTER EXTENSION vector UPDATE;`."
    elif status.pgvector_available:
        detail = (
            f"not installed in this database (version {status.pgvector_available} is available)"
        )
        fix = "Run `CREATE EXTENSION vector;` in the Lumen database."
    else:
        detail = "not installed on this Postgres server"
        fix = (
            "Install pgvector 0.8 or later (for example the postgresql-16-pgvector "
            "package), then run `CREATE EXTENSION vector;`."
        )
    return [postgres, Check("pgvector", "fail", detail, fix)]


RLS_FIX = (
    "Give each job its own role: `lumen init --force --admin-url postgresql://...` creates "
    "lumen_app, lumen_worker (BYPASSRLS) and lumen_admin (BYPASSRLS). Or give the login "
    "named above BYPASSRLS."
)


def rls_check(settings: Settings, status: DatabaseStatus) -> Check:
    """Row-level security (DESIGN §6.4): lumen_app is filtered, so the worker and admin
    logins must bypass it, or ingestion fails and admin screens show nothing."""
    name = "Row-level security"
    if not status.reachable:
        return Check(name, "skip", "Postgres is not reachable")
    problems = asyncio.run(logins_without_rls_bypass(settings))
    if problems is None:
        return Check(
            name,
            "warn",
            "could not sign in as the worker or admin login to check",
            "Check `database.worker_url` and `database.admin_url` in the config.",
        )
    if problems:
        detail = f"{' and '.join(problems)} can't bypass row-level security"
        return Check(name, "fail", detail, RLS_FIX)
    return Check(name, "ok", "worker and admin logins bypass it; the app login is filtered")


def key_store_check(settings: Settings) -> Check:
    provider = settings.security.key_provider
    if read_secret(MASTER_KEY, settings):
        where = (
            "OS key store"
            if provider == "keyring"
            else f"key file in {settings.security.secrets_path}"
        )
        status: Status = "ok" if provider == "keyring" else "warn"
        fix = (
            ""
            if provider == "keyring"
            else "Prefer an OS key store; keep the key file private and backed up."
        )
        return Check("Key store", status, f"master key found ({where})", fix)
    return Check(
        "Key store", "fail", f"no master key ({provider})", "Run `lumen init` to create one."
    )


def disk_space_status(free_bytes: int) -> Status:
    """Under 2 GB free is a failure, under 10 GB a warning."""
    if free_bytes < 2 * GB:
        return "fail"
    return "warn" if free_bytes < 10 * GB else "ok"


def disk_check(settings: Settings) -> Check:
    folder = settings.storage.files_path
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    free = shutil.disk_usage(folder).free
    status = disk_space_status(free)
    fix = (
        ""
        if status == "ok"
        else "Free some space: models, files and the database need room to grow."
    )
    return Check("Disk space", status, f"{free / GB:.0f} GB free at {folder}", fix)


def model_checks(settings: Settings) -> list[Check]:
    models = settings.models.cache_path
    repo = settings.search.embedding_model
    hf_folder = models / "hf" / f"models--{repo.replace('/', '--')}"
    fix = (
        "Run `lumen init --force` (downloads them) or `lumen init --force --models-from <folder>`."
    )
    embedding = (
        Check("Embedding model", "ok", repo)
        if hf_folder.is_dir()
        else Check("Embedding model", "warn", f"{repo} not downloaded to {models}", fix)
    )
    docling = models / "docling"
    docling_check = (
        Check("Docling models", "ok", str(docling))
        if docling.is_dir() and any(docling.iterdir())
        else Check(
            "Docling models", "warn", "not downloaded (Docling downloads them on first use)", fix
        )
    )
    return [embedding, docling_check]


def spacy_check() -> Check:
    if importlib.util.find_spec("en_core_web_lg") is not None:
        return Check("spaCy model", "ok", "en_core_web_lg")
    return Check(
        "spaCy model",
        "fail",
        "en_core_web_lg is missing",
        "Reinstall Lumen (`uv sync`); the model is one of its packages.",
    )


def plugin_check(settings: Settings) -> Check:
    try:
        load_plugins()
    except PluginError as error:
        return Check(
            "Plugins", "fail", str(error), "Fix or uninstall the plugin package named above."
        )
    registered = "; ".join(describe_plugins())
    problems = plugin_setting_problems(settings)
    if problems:
        detail = f"{' '.join(problems)} (registered: {registered})"
        return Check("Plugins", "fail", detail, "Install the plugin or change the setting.")
    return Check("Plugins", "ok", f"registered: {registered}")


def ollama_running() -> bool:
    """True if Ollama answers on its default address."""
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/version", timeout=1):  # noqa: S310
            return True
    except OSError:
        return False


def ollama_check() -> Check:
    if ollama_running():
        return Check("Ollama", "ok", "running at http://127.0.0.1:11434 (optional)")
    return Check("Ollama", "skip", "not running (optional: only for local chat models)")


def providers_check() -> Check:
    return Check(
        "AI model providers", "skip", "none configured yet (added in the portal, task 6.2)"
    )


def run_checks(settings: Settings, config_file: Path | None) -> list[Check]:
    """Every check, in the order they are shown."""
    status = asyncio.run(database_status(settings))
    return [
        python_check(),
        config_check(config_file),
        *database_checks(status),
        rls_check(settings, status),
        key_store_check(settings),
        disk_check(settings),
        *model_checks(settings),
        spacy_check(),
        plugin_check(settings),
        ollama_check(),
        providers_check(),
    ]
