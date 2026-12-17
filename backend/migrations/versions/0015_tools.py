"""Live tools (task 8.1, DESIGN §5.5, §13).

`tools` exactly as DESIGN §5.5: an MCP server's tool or an HTTP tool, with its settings
(`config`: MCP url or command; HTTP method, url, JSON schema), its secrets encrypted with
the `secrets` data key, the principals allowed to use it, and whether a person must
confirm each call. Tasks 8.2 and 8.3 add the MCP client and the HTTP calls.

Revision ID: 0015
Revises: 0014
"""

from __future__ import annotations

from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

RUNTIME_ROLES = ("lumen_app", "lumen_worker", "lumen_admin")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE tools (
          id uuid PRIMARY KEY,
          kind text NOT NULL CHECK (kind IN ('mcp','http')),
          name text UNIQUE NOT NULL,
          description text NOT NULL,
          config jsonb NOT NULL,
          secrets_enc bytea,
          allowed text[] NOT NULL DEFAULT '{everyone}',
          needs_confirmation boolean NOT NULL DEFAULT false,
          enabled boolean NOT NULL DEFAULT true
        )
        """
    )
    roles = ", ".join(f"'{role}'" for role in RUNTIME_ROLES)
    op.execute(
        f"""
        DO $$
        DECLARE r text;
        BEGIN
          FOREACH r IN ARRAY ARRAY[{roles}] LOOP
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = r) THEN
              EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE tools TO %I', r);
            END IF;
          END LOOP;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS tools")
