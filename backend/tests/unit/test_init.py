"""`lumen init` (task 0.6): config, folders, master key, database password, models."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from lumen import install
from lumen.cli import app
from lumen.config import load_settings
from lumen.crypto import secrets

runner = CliRunner()


def run_init(*args: str) -> tuple[int, str]:
    result = runner.invoke(app, ["init", "--skip-models", *args])
    return result.exit_code, result.output


def read_config(home: Path) -> dict[str, object]:
    data: dict[str, object] = yaml.safe_load((home / ".lumen" / "lumen.yaml").read_text())
    return data


# --- The Check (part 1): init on a clean machine ---------------------------------------------


def test_init_creates_config_folders_and_master_key(lumen_home: Path, memory_keyring) -> None:  # type: ignore[no-untyped-def]
    code, output = run_init()
    assert code == 0, output
    lumen = lumen_home / ".lumen"
    assert (lumen / "lumen.yaml").is_file()
    assert (lumen / "files").is_dir()
    assert (lumen / "models").is_dir()
    assert memory_keyring.get_password("lumen", "master-key")
    assert "lumen serve" in output and "lumen doctor" in output  # next steps
    settings = load_settings()
    assert settings.security.key_provider == "keyring"
    assert settings.storage.files_path == lumen / "files"


@pytest.mark.parametrize(
    ("profile", "workers", "threads", "rerank_top"),
    [("small", 2, 4, 15), ("standard", 6, 8, 20)],
)
def test_profiles_set_their_defaults(
    lumen_home: Path, profile: str, workers: int, threads: int, rerank_top: int
) -> None:
    code, output = run_init("--profile", profile)
    assert code == 0, output
    settings = load_settings()
    assert settings.jobs.process_document_workers == workers
    assert settings.models.cpu_threads == threads
    assert settings.search.rerank_top == rerank_top
    assert settings.search.reranker == "none"  # ADR 0001 (D2)
    assert settings.search.embedding_model == "microsoft/harrier-oss-v1-0.6b"


def test_init_does_not_overwrite_without_force(lumen_home: Path) -> None:
    assert run_init()[0] == 0
    code, output = run_init("--profile", "standard")
    assert code == 1
    assert "already exists" in output
    assert run_init("--profile", "standard", "--force")[0] == 0
    assert load_settings().jobs.process_document_workers == 6


def test_master_key_is_kept_on_a_second_init(lumen_home: Path, memory_keyring) -> None:  # type: ignore[no-untyped-def]
    run_init()
    first = memory_keyring.get_password("lumen", "master-key")
    run_init("--force")
    assert memory_keyring.get_password("lumen", "master-key") == first


# --- Database URL: the password goes to the key store, never into the YAML -------------------


def test_database_password_goes_to_the_key_store(lumen_home: Path, memory_keyring) -> None:  # type: ignore[no-untyped-def]
    code, output = run_init(
        "--database-url", "postgresql://lumen_app:s3cret-pw@db.example:5432/lumen"
    )
    assert code == 0, output
    text = (lumen_home / ".lumen" / "lumen.yaml").read_text()
    assert "s3cret-pw" not in text
    assert "s3cret-pw" not in output
    expected = "postgresql+asyncpg://lumen_app@db.example:5432/lumen"
    assert read_config(lumen_home)["database"] == {
        "url": expected,
        "worker_url": expected,
        "admin_url": expected,
        "migrator_url": expected,
    }
    assert memory_keyring.get_password("lumen", "database-password") == "s3cret-pw"


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("postgresql://u@h/db", "postgresql+asyncpg://u@h/db"),
        ("postgres://u@h:5433/db", "postgresql+asyncpg://u@h:5433/db"),
        ("postgresql+asyncpg://u@h/db", "postgresql+asyncpg://u@h/db"),
    ],
)
def test_database_url_is_normalised(given: str, expected: str) -> None:
    assert install.normalise_database_url(given) == expected


def test_bad_database_url_fails(lumen_home: Path) -> None:
    code, output = run_init("--database-url", "mysql://u@h/db")
    assert code == 2
    assert "postgresql://" in output


# --- No OS key store: fall back to a key file, loudly ------------------------------------------


def test_falls_back_to_a_key_file_with_a_loud_warning(lumen_home: Path, broken_keyring) -> None:  # type: ignore[no-untyped-def]
    code, output = run_init()
    assert code == 0, output
    assert "WARNING" in output and "key file" in output
    key_file = lumen_home / ".lumen" / "secrets" / "master-key"
    assert key_file.is_file() and len(key_file.read_text().strip()) >= 40
    settings = load_settings()
    assert settings.security.key_provider == "file"
    assert secrets.read_secret("master-key", settings) == key_file.read_text().strip()


def test_dev_uses_a_key_file(lumen_home: Path, memory_keyring) -> None:  # type: ignore[no-untyped-def]
    code, output = run_init("--dev")
    assert code == 0, output
    assert memory_keyring.get_password("lumen", "master-key") is None
    assert (lumen_home / ".lumen" / "secrets" / "master-key").is_file()
    assert "development" in output


# --- Models ------------------------------------------------------------------------------------


def test_models_from_a_folder(lumen_home: Path, tmp_path: Path) -> None:
    bundle = tmp_path / "bundle-models"
    (bundle / "hf" / "models--microsoft--harrier-oss-v1-0.6b").mkdir(parents=True)
    (bundle / "hf" / "models--microsoft--harrier-oss-v1-0.6b" / "weights.bin").write_text("x")
    (bundle / "docling").mkdir()
    result = runner.invoke(app, ["init", "--models-from", str(bundle)])
    assert result.exit_code == 0, result.output
    models = lumen_home / ".lumen" / "models"
    assert (models / "hf" / "models--microsoft--harrier-oss-v1-0.6b" / "weights.bin").is_file()


def test_models_from_a_missing_folder_fails(lumen_home: Path, tmp_path: Path) -> None:
    result = runner.invoke(app, ["init", "--models-from", str(tmp_path / "nope")])
    assert result.exit_code == 2


def test_downloads_the_default_models(lumen_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, Path]] = []
    monkeypatch.setattr(
        install, "download_hf_model", lambda repo, folder: calls.append((repo, folder))
    )
    monkeypatch.setattr(
        install, "download_docling_models", lambda folder: calls.append(("docling", folder))
    )
    result = runner.invoke(app, ["init"])
    assert result.exit_code == 0, result.output
    models = lumen_home / ".lumen" / "models"
    assert ("microsoft/harrier-oss-v1-0.6b", models / "hf") in calls
    assert ("docling", models / "docling") in calls
    assert not any("Reranker" in repo for repo, _ in calls)  # no reranker by default (ADR 0001)
