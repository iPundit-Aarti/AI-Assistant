"""Task 11.2 Check, DESIGN §19.1 "Admin misuse": an append-only audit log (§5.5); personal
lookups need a written reason; **View as** is audited.

The controls come from tasks 2.1, 4.4 and 5.5; their tests are run here too."""

# The fixtures are imported and used as arguments; the imported tests run here as well.
# ruff: noqa: F401, F811

from __future__ import annotations

import asyncio

import asyncpg

from lumen import audit

from ..integration.test_access_admin import corpus, test_view_as_is_audited_without_the_question
from ..integration.test_admin_api import admin, env
from ..integration.test_auth import (
    client,
    dsn,
    test_audit_log_rows_cannot_be_changed_by_the_app,
    test_check_each_admin_change_writes_an_audit_row,
)
from ..integration.test_personal_tools import (
    clean_state,
    hr_data,
    test_a_lookup_without_a_written_reason_is_refused,
    test_check_an_hr_admin_looks_someone_up_with_a_reason_and_it_is_audited,
)

RUNTIME_LOGINS = ("lumen_app", "lumen_worker", "lumen_admin")
CHANGES = (
    "UPDATE audit_log SET action = 'covered.up'",
    "DELETE FROM audit_log",
    "TRUNCATE audit_log",
)


def test_no_runtime_login_can_change_or_remove_audit_rows(dsn: str) -> None:
    """Not even the admin portal's own login, which bypasses row-level security."""

    async def scenario() -> tuple[list[str], int]:
        conn = await asyncpg.connect(dsn)
        try:
            await audit.write(conn, None, "test.event")
            allowed = []
            for login in RUNTIME_LOGINS:
                await conn.execute(f"SET ROLE {login}")
                for change in CHANGES:
                    try:
                        await conn.execute(change)
                        allowed.append(f"{login}: {change}")
                    except asyncpg.InsufficientPrivilegeError:
                        pass
                await audit.write(conn, None, f"test.{login}")  # adding rows still works
                await conn.execute("RESET ROLE")
            return allowed, await conn.fetchval("SELECT count(*) FROM audit_log")
        finally:
            await conn.close()

    allowed, rows = asyncio.run(scenario())
    assert allowed == []
    assert rows == 1 + len(RUNTIME_LOGINS)
