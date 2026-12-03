"""`lumen doctor` (task 0.6): every check from DESIGN §21.1, each failure with a fix."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from lumen import doctor
from lumen.cli import app
from lumen.config import Settings
from lumen.db.health import DatabaseStatus

runner = CliRunner()

CHECK_NAMES = [
    "Python",
    "Config file",
    "Postgres",
    "pgvector",
    "Row-level security",
    "Key store",
    "Disk space",
    "Embedding model",
    "Docling models",
    "spaCy model",
    "Plugins",
    "Ollama",
    "AI model providers",
]


@pytest.fixture
def no_database(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake(settings: Settings) -> DatabaseStatus:
        return DatabaseStatus(False, None, None, "connection refused")

    monkeypatch.setattr(doctor, "database_status", fake)
    monkeypatch.setattr(doctor, "ollama_running", lambda: False)


def test_check_doctor_shows_all_checks(lumen_home: Path, no_database: None) -> None:
    """The Check: `lumen doctor` shows all checks."""
    result = runner.invoke(app, ["doctor"])
    for name in CHECK_NAMES:
        assert name in result.output, name
    assert result.exit_code == 1  # no database, no config: failures


def test_every_failure_has_a_fix(lumen_home: Path, no_database: None) -> None:
    for check in doctor.run_checks(Settings(), None):
        if check.status == "fail":
            assert check.fix, check.name


def test_database_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    ok = DatabaseStatus(True, "16.4", "0.8.0", None)
    old = DatabaseStatus(True, "16.2", "0.6.2", None)
    missing = DatabaseStatus(True, "16.2", None, None)
    assert [c.status for c in doctor.database_checks(ok)] == ["ok", "ok"]
    assert [c.status for c in doctor.database_checks(old)][1] == "fail"
    assert "0.8" in doctor.database_checks(old)[1].fix
    assert "CREATE EXTENSION" in doctor.database_checks(missing)[1].fix
    down = doctor.database_checks(DatabaseStatus(False, None, None, "refused"))
    assert [c.status for c in down] == ["fail", "skip"]


def test_key_store_check(lumen_home: Path, memory_keyring) -> None:  # type: ignore[no-untyped-def]
    assert doctor.key_store_check(Settings()).status == "fail"
    memory_keyring.set_password("lumen", "master-key", "k" * 44)
    check = doctor.key_store_check(Settings())
    assert check.status == "ok"
    assert "k" * 10 not in check.detail  # never show the key


def test_disk_space_levels() -> None:
    gb = 1024**3
    assert doctor.disk_space_status(50 * gb) == "ok"
    assert doctor.disk_space_status(5 * gb) == "warn"
    assert doctor.disk_space_status(1 * gb) == "fail"


def test_after_init_the_local_checks_pass(lumen_home: Path, no_database: None) -> None:
    runner.invoke(app, ["init", "--skip-models"])
    from lumen.config import load_settings

    checks = {
        c.name: c for c in doctor.run_checks(load_settings(), lumen_home / ".lumen" / "lumen.yaml")
    }
    assert checks["Config file"].status == "ok"
    assert checks["Key store"].status == "ok"
    assert checks["Python"].status == "ok"
    assert checks["Ollama"].status == "skip"  # optional
    assert checks["Embedding model"].status == "warn"  # --skip-models


def test_rls_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """Task 4.3: the worker and admin logins must bypass row-level security."""
    up = DatabaseStatus(True, "16.4", "0.8.0", None)
    down = DatabaseStatus(False, None, None, "refused")
    answers: dict[str, list[str] | None] = {"now": []}

    async def fake(settings: Settings) -> list[str] | None:
        return answers["now"]

    monkeypatch.setattr(doctor, "logins_without_rls_bypass", fake)
    assert doctor.rls_check(Settings(), down).status == "skip"
    assert doctor.rls_check(Settings(), up).status == "ok"
    answers["now"] = ["worker_url"]
    check = doctor.rls_check(Settings(), up)
    assert check.status == "fail" and "worker_url" in check.detail
    assert "--admin-url" in check.fix and "BYPASSRLS" in check.fix
    answers["now"] = None
    assert doctor.rls_check(Settings(), up).status == "warn"
