"""Alembic environment for Lumen (task 1.1). Settings come from `lumen.db.migrate`:
`url` (asyncpg) and, for tests, `role` to switch to after connecting."""

from __future__ import annotations

import asyncio

from alembic import context
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from lumen.db.models import Base
from lumen.db.setup import ROLES

config = context.config


def run_on(connection: Connection) -> None:
    role = config.attributes.get("role")
    if role:
        if role not in ROLES:  # only names from our fixed list go into SQL
            raise ValueError(f"unknown role {role!r}")
        connection.exec_driver_sql(f'SET ROLE "{role}"')
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run() -> None:
    engine = create_async_engine(config.attributes["url"], poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(run_on)
            await connection.commit()
    finally:
        await engine.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline (SQL script) migrations are not supported.")
asyncio.run(run())
