"""Accounts and groups for people signing in through the login provider (DESIGN §5.1,
§19.2, task 4.1). Security critical.

A person is found by the provider's subject id, else by email. An account found by email
is linked to the subject on first use; an account already linked to a different subject
is refused (someone else's login claiming the same email). Unknown people get a new,
non-admin account without a password. Suspended and deleted accounts are refused.

Groups in the token are synced at every sign-in: the person ends up a member of exactly
the claimed groups among those the login provider manages (`kind = 'group'`,
`managed_by = 'idp'`). Portal roles and source groups are never touched here. The
person's cached principals are cleared once the change is committed.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import asyncpg

from lumen.access.principals import forget
from lumen.auth.oidc import Identity, OidcFailed
from lumen.ids import uuid7


@dataclass(frozen=True)
class SignedInPerson:
    """The account a sign-in ended in, and how its group memberships changed."""

    user_id: uuid.UUID
    groups_added: int
    groups_removed: int


async def sign_in_person(conn: asyncpg.Connection, identity: Identity) -> SignedInPerson:
    """Match or create the account and sync its groups, in one transaction. Raises
    OidcFailed (`oidc_account_conflict`, `oidc_account_inactive`) and changes nothing."""
    async with conn.transaction():
        row = await conn.fetchrow(
            "SELECT id, email, status, external_id FROM users WHERE external_id = $1 FOR UPDATE",
            identity.subject,
        )
        if row is None:
            row = await conn.fetchrow(
                "SELECT id, email, status, external_id FROM users WHERE email = $1 FOR UPDATE",
                identity.email,
            )
            if row is not None and row["external_id"] is not None:
                raise OidcFailed("oidc_account_conflict")
        if row is None:
            user_id = uuid7()
            await conn.execute(
                "INSERT INTO users (id, email, display_name, external_id) VALUES ($1, $2, $3, $4)",
                user_id,
                identity.email,
                identity.display_name,
                identity.subject,
            )
        else:
            if row["status"] != "active":
                raise OidcFailed("oidc_account_inactive")
            user_id = row["id"]
            # Link on first use; keep the provider's name and email up to date (an email
            # another account already uses stays as it was).
            await conn.execute(
                """
                UPDATE users SET external_id = $2,
                  display_name = coalesce($3, display_name),
                  email = CASE WHEN EXISTS (SELECT 1 FROM users o WHERE o.email = $4
                                            AND o.id <> $1) THEN email ELSE $4 END
                WHERE id = $1
                """,
                user_id,
                identity.subject,
                identity.display_name,
                identity.email,
            )
        await conn.execute("UPDATE users SET last_login_at = now() WHERE id = $1", user_id)
        added, removed = await sync_groups(conn, user_id, identity.groups)
    forget(user_id)  # after the commit: the next request sees the new groups (task 4.2)
    return SignedInPerson(user_id=user_id, groups_added=added, groups_removed=removed)


async def sync_groups(
    conn: asyncpg.Connection, user_id: uuid.UUID, groups: list[str]
) -> tuple[int, int]:
    """Make the person a member of exactly `groups` among the provider's groups (new
    groups are created). Returns (memberships added, memberships removed)."""
    await conn.execute(
        """
        INSERT INTO groups (id, kind, key, display_name, managed_by)
        SELECT id, 'group', key, key, 'idp' FROM unnest($1::uuid[], $2::text[]) AS t(id, key)
        ON CONFLICT (kind, key) DO NOTHING
        """,
        [uuid7() for _ in groups],
        groups,
    )
    removed = await conn.fetchval(
        """
        WITH gone AS (
          DELETE FROM group_members m USING groups g
          WHERE m.group_id = g.id AND m.user_id = $1 AND g.kind = 'group'
            AND g.managed_by = 'idp' AND NOT (g.key = ANY($2::text[]))
          RETURNING 1)
        SELECT count(*) FROM gone
        """,
        user_id,
        groups,
    )
    added = await conn.fetchval(
        """
        WITH new AS (
          INSERT INTO group_members (group_id, user_id)
          SELECT g.id, $1 FROM groups g WHERE g.kind = 'group' AND g.key = ANY($2::text[])
          ON CONFLICT DO NOTHING
          RETURNING 1)
        SELECT count(*) FROM new
        """,
        user_id,
        groups,
    )
    return int(added), int(removed)
