"""People and groups (task 4.1): the remaining tables of DESIGN §5.1: `groups`,
`group_members`, `role_grants`, `source_identities`. Grants as in §5.6.

Revision ID: 0006
Revises: 0005
"""

from __future__ import annotations

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

TABLES = ["groups", "group_members", "role_grants", "source_identities"]  # dropped in reverse
RUNTIME_ROLES = ("lumen_app", "lumen_worker", "lumen_admin")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE groups (
          id uuid PRIMARY KEY,
          kind text NOT NULL CHECK (kind IN ('role','group','source')),
          key text NOT NULL,
          display_name text NOT NULL,
          managed_by text NOT NULL,
          UNIQUE (kind, key)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE group_members (
          group_id uuid REFERENCES groups(id) ON DELETE CASCADE,
          user_id uuid REFERENCES users(id) ON DELETE CASCADE,
          PRIMARY KEY (group_id, user_id)
        )
        """
    )
    op.execute("CREATE INDEX group_members_user ON group_members (user_id)")
    op.execute(
        """
        CREATE TABLE role_grants (
          role_id uuid REFERENCES groups(id) ON DELETE CASCADE,
          group_id uuid REFERENCES groups(id) ON DELETE CASCADE,
          PRIMARY KEY (role_id, group_id)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE source_identities (
          connector_id uuid NOT NULL,
          external_user_id text NOT NULL,
          email citext,
          user_id uuid REFERENCES users(id) ON DELETE SET NULL,
          PRIMARY KEY (connector_id, external_user_id)
        )
        """
    )
    roles = ", ".join(f"'{role}'" for role in RUNTIME_ROLES)
    tables = ", ".join(TABLES)
    op.execute(
        f"""
        DO $$
        DECLARE r text;
        BEGIN
          FOREACH r IN ARRAY ARRAY[{roles}] LOOP
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = r) THEN
              EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE {tables} TO %I', r);
            END IF;
          END LOOP;
        END $$;
        """
    )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table}")
