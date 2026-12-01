"""Database set-up by `lumen init --admin-url` (task 1.1): roles, URLs, passwords."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from typer.testing import CliRunner

from lumen import install
from lumen.cli import app
from lumen.config import Settings
from lumen.db import setup
from lumen.db.health import connection_dsn

runner = CliRunner()


def test_the_four_roles_from_the_design() -> None:
    assert setup.ROLES == {
        "lumen_migrator": "LOGIN",
        "lumen_app": "LOGIN",
        "lumen_worker": "LOGIN BYPASSRLS",
        "lumen_admin": "LOGIN BYPASSRLS",
    }


def test_role_urls_use_the_admin_server_and_the_new_database() -> None:
    urls = setup.role_urls("postgresql://postgres@db.example:5433/postgres", "lumen")
    assert urls == {
        "url": "postgresql+asyncpg://lumen_app@db.example:5433/lumen",
        "worker_url": "postgresql+asyncpg://lumen_worker@db.example:5433/lumen",
        "admin_url": "postgresql+asyncpg://lumen_admin@db.example:5433/lumen",
        "migrator_url": "postgresql+asyncpg://lumen_migrator@db.example:5433/lumen",
    }


def test_each_role_password_has_its_own_secret(memory_keyring) -> None:  # type: ignore[no-untyped-def]
    memory_keyring.set_password("lumen", "database-password-lumen_app", "app-pw")
    settings = Settings.model_validate(
        {"database": {"url": "postgresql+asyncpg://lumen_app@localhost:5432/lumen"}}
    )
    assert connection_dsn(settings) == "postgresql://lumen_app:app-pw@localhost:5432/lumen"


def test_bad_database_name_is_refused() -> None:
    with pytest.raises(install.InitUsageError):
        setup.check_database_name("lumen; DROP DATABASE x")


@pytest.fixture
def fake_database(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Records what init asks the database to do, without a database."""
    seen: dict[str, Any] = {}

    async def fake_create(admin_dsn: str, database: str, passwords: dict[str, str | None]) -> None:
        seen["admin_dsn"], seen["database"], seen["passwords"] = admin_dsn, database, passwords

    monkeypatch.setattr(install, "create_database_and_roles", fake_create)
    monkeypatch.setattr(install, "migrate_up", lambda settings: seen.setdefault("migrated", True))
    return seen


def test_init_with_admin_url_sets_up_the_database(
    lumen_home: Path,
    memory_keyring,
    fake_database: dict[str, Any],  # type: ignore[no-untyped-def]
) -> None:
    result = runner.invoke(
        app,
        [
            "init",
            "--skip-models",
            "--admin-url",
            "postgresql://postgres:admin-pw@localhost:5432/postgres",
        ],
    )
    assert result.exit_code == 0, result.output
    assert fake_database["database"] == "lumen"
    assert fake_database["migrated"] is True
    config = yaml.safe_load((lumen_home / ".lumen" / "lumen.yaml").read_text())
    assert (
        config["database"]["migrator_url"]
        == "postgresql+asyncpg://lumen_migrator@localhost:5432/lumen"
    )
    assert config["database"]["url"] == "postgresql+asyncpg://lumen_app@localhost:5432/lumen"
    for role in setup.ROLES:
        stored = memory_keyring.get_password("lumen", f"database-password-{role}")
        assert stored and len(stored) >= 32
        assert fake_database["passwords"][role] == stored
    text = (lumen_home / ".lumen" / "lumen.yaml").read_text() + result.output
    assert "admin-pw" not in text  # the admin password is never stored or shown
    assert not any("admin-pw" in v for v in memory_keyring.values.values())


def test_init_keeps_role_passwords_on_a_second_run(
    lumen_home: Path,
    memory_keyring,
    fake_database: dict[str, Any],  # type: ignore[no-untyped-def]
) -> None:
    args = ["init", "--skip-models", "--admin-url", "postgresql://postgres:x@localhost/postgres"]
    runner.invoke(app, args)
    first = memory_keyring.get_password("lumen", "database-password-lumen_app")
    runner.invoke(app, [*args, "--force"])
    assert memory_keyring.get_password("lumen", "database-password-lumen_app") == first


def test_admin_url_and_database_url_together_are_refused(lumen_home: Path) -> None:
    result = runner.invoke(
        app,
        [
            "init",
            "--skip-models",
            "--admin-url",
            "postgresql://a@h/p",
            "--database-url",
            "postgresql://b@h/l",
        ],
    )
    assert result.exit_code == 2


def test_init_asks_for_the_admin_password_when_needed(
    lumen_home: Path, fake_database: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def works_only_with_password(admin_dsn: str) -> bool:
        return "secret" in admin_dsn

    monkeypatch.setattr(install, "admin_login_works", works_only_with_password)
    result = runner.invoke(
        app,
        ["init", "--skip-models", "--admin-url", "postgresql://postgres@localhost/postgres"],
        input="secret\n",
    )
    assert result.exit_code == 0, result.output
    assert "postgres:secret@" in fake_database["admin_dsn"]
    assert "secret" not in result.output
