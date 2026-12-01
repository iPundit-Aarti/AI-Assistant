"""Settings: defaults, YAML file, LUMEN_ environment variables (DESIGN §22)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from pydantic import ValidationError

from lumen import config
from lumen.config import Settings, find_config_file, load_settings


@pytest.fixture(autouse=True)
def isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """No real config file or LUMEN_ variable from this machine leaks into a test."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setenv("HOME", str(home))  # used by expanduser() on Linux and macOS
    monkeypatch.setenv("USERPROFILE", str(home))  # and on Windows
    monkeypatch.setattr(config, "VM_CONFIG_FILE", tmp_path / "etc" / "lumen.yaml")
    for name in list(os.environ):
        if name.upper().startswith("LUMEN_"):
            monkeypatch.delenv(name)
    return home


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_defaults_match_design(isolated: Path) -> None:
    settings = load_settings()
    assert settings.server.host == "127.0.0.1"
    assert settings.server.port == 8600
    assert settings.search.embedding_dimensions == 1024
    assert settings.search.embedding_model == "microsoft/harrier-oss-v1-0.6b"  # ADR 0001
    assert settings.search.reranker == "none"  # ADR 0001 (D2)
    assert settings.search.rerank_top == 20
    assert settings.handover.time_limit_minutes == 10
    assert settings.retention.audit_days == 730
    assert settings.storage.files_path == isolated / ".lumen" / "files"
    assert settings.models.cache_path == isolated / ".lumen" / "models"


def test_yaml_file_overrides_defaults(tmp_path: Path) -> None:
    path = write(
        tmp_path / "lumen.yaml",
        "server:\n  port: 9100\nsearch:\n  rerank_top: 15\n  reranker: none\n",
    )
    settings = load_settings(path)
    assert settings.server.port == 9100
    assert settings.server.host == "127.0.0.1"  # untouched values keep their defaults
    assert settings.search.rerank_top == 15
    assert settings.search.reranker == "none"


def test_environment_overrides_yaml(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = write(tmp_path / "lumen.yaml", "server:\n  host: 0.0.0.0\n  port: 9100\n")
    monkeypatch.setenv("LUMEN_SERVER__PORT", "9000")
    monkeypatch.setenv("LUMEN_HANDOVER__ENABLED", "false")
    settings = load_settings(path)
    assert settings.server.port == 9000
    assert settings.server.host == "0.0.0.0"  # noqa: S104 (value from the YAML file)
    assert settings.handover.enabled is False


def test_unrelated_lumen_variables_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LUMEN_TEST_DATABASE_URL", "postgresql://x@y/z")  # used by CI
    assert load_settings().server.port == 8600


def test_unknown_yaml_key_fails(tmp_path: Path) -> None:
    path = write(tmp_path / "lumen.yaml", "server:\n  prot: 9000\n")
    with pytest.raises(ValidationError):
        load_settings(path)


def test_wrong_value_fails(tmp_path: Path) -> None:
    path = write(tmp_path / "lumen.yaml", "search:\n  language: klingon\n")
    with pytest.raises(ValidationError):
        load_settings(path)


def test_home_folder_is_expanded(tmp_path: Path, isolated: Path) -> None:
    path = write(tmp_path / "lumen.yaml", "storage:\n  files_path: ~/data/files\n")
    assert load_settings(path).storage.files_path == isolated / "data" / "files"


def test_missing_explicit_file_fails(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_settings(tmp_path / "nope.yaml")


def test_find_prefers_lumen_config_variable(
    tmp_path: Path, isolated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(isolated / ".lumen" / "lumen.yaml", "")
    chosen = write(tmp_path / "custom.yaml", "server:\n  port: 9200\n")
    monkeypatch.setenv("LUMEN_CONFIG", str(chosen))
    assert find_config_file() == chosen
    assert load_settings().server.port == 9200


def test_find_uses_home_then_vm_file(tmp_path: Path, isolated: Path) -> None:
    assert find_config_file() is None
    vm = write(config.VM_CONFIG_FILE, "")
    assert find_config_file() == vm
    local = write(isolated / ".lumen" / "lumen.yaml", "")
    assert find_config_file() == local


def test_settings_from_a_file_can_be_sent_to_other_processes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The worker's process pool pickles the settings (task 1.10 found this with a real run)."""
    import pickle  # noqa: PLC0415

    config = tmp_path / "lumen.yaml"
    config.write_text("jobs:\n  process_document_workers: 3\n", encoding="utf-8")
    monkeypatch.setenv("LUMEN_MODELS__CPU_THREADS", "5")
    settings = load_settings(config)
    copy = pickle.loads(pickle.dumps(settings))  # noqa: S301
    assert type(copy) is Settings
    assert copy.jobs.process_document_workers == 3  # from the file
    assert copy.models.cpu_threads == 5  # the environment still wins
