"""Creating administrators from the command line (`lumen create-admin`, task 2.1)."""

from __future__ import annotations

import uuid

import asyncpg

from lumen import audit
from lumen.auth.passwords import check_new_password, hash_password
from lumen.errors import LumenError
from lumen.ids import uuid7


class AdminExists(LumenError):
    """The email belongs to an existing account."""

    code = "admin_exists"


async def create_admin(
    conn: asyncpg.Connection,
    email: str,
    password: str,
    display_name: str | None = None,
    *,
    reset: bool = False,
) -> tuple[uuid.UUID, bool]:
    """Create an active admin with a local password; with `reset`, an existing account
    gets the new password and becomes an active admin. Returns (user id, created)."""
    check_new_password(password)
    email = email.strip()
    async with conn.transaction():
        existing = await conn.fetchval("SELECT id FROM users WHERE email = $1", email)
        if existing is not None and not reset:
            raise AdminExists(
                f"An account with {email} already exists. Use --reset to give it a new "
                "password and make it an admin."
            )
        if existing is not None:
            await conn.execute(
                "UPDATE users SET password_hash = $2, is_admin = true, "
                "admin_by_designation = false, status = 'active', "
                "display_name = coalesce($3, display_name) WHERE id = $1",
                existing,
                hash_password(password),
                display_name,
            )
            # Sessions signed in with the old password end now.
            await conn.execute("DELETE FROM sessions WHERE user_id = $1", existing)
            await audit.write(conn, None, "user.reset_admin_password", target=f"user:{existing}")
            return existing, False
        user_id = uuid7()
        await conn.execute(
            "INSERT INTO users (id, email, display_name, password_hash, is_admin) "
            "VALUES ($1, $2, $3, $4, true)",
            user_id,
            email,
            display_name,
            hash_password(password),
        )
        await audit.write(
            conn, None, "user.create_admin", target=f"user:{user_id}", details={"is_admin": True}
        )
        return user_id, True
