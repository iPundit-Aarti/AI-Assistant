"""Database migrations with Alembic (task 1.1). `lumen migrate` runs them as lumen_migrator.

The migration scripts live in `backend/migrations/` (DESIGN §4). A release wheel carries a
copy in `lumen/_migrations/` (made by `scripts/build_release.py`, task 2.9), so an installed
Lumen can migrate without the source tree.
"""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config

from lumen.config import Settings
from lumen.db.health import dsn_for
from lumen.db.setup import ROLES

SOURCE_MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations"
PACKAGED_MIGRATIONS = Path(__file__).resolve().parents[1] / "_migrations"


def migrations_folder() -> Path:
    """The source folder in a checkout, else the copy inside the installed package."""
    for folder in (SOURCE_MIGRATIONS, PACKAGED_MIGRATIONS):
        if (folder / "env.py").is_file():
            return folder
    raise FileNotFoundError(
        f"no migrations found in {SOURCE_MIGRATIONS} or {PACKAGED_MIGRATIONS}; "
        "build the wheel with scripts/build_release.py"
    )


def alembic_config(dsn: str, role: str | None = None) -> Config:
    """Alembic settings in code (no alembic.ini): where the scripts are and how to connect."""
    config = Config()
    config.set_main_option("script_location", str(migrations_folder()))
    config.attributes["url"] = dsn.replace("postgresql://", "postgresql+asyncpg://", 1)
    config.attributes["role"] = role
    return config


def migrate(dsn: str, target: str = "head", *, role: str | None = None, down: bool = False) -> None:
    """Upgrade to `target` (default: the newest), or with `down` go back to it ("base" =
    empty). `role` switches to that Lumen role after connecting (tests use the superuser)."""
    if role is not None and role not in ROLES:
        raise ValueError(f"unknown role {role!r}")
    config = alembic_config(dsn, role)
    if down:
        command.downgrade(config, target)
    else:
        command.upgrade(config, target)


def migrator_dsn(settings: Settings) -> str:
    """lumen_migrator's connection string, with its password from the key store."""
    return dsn_for(settings.database.migrator_url, settings)
