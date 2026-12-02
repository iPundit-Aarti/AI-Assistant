"""Sessions for signing in (task 2.1): DESIGN §5.1 `sessions`. The token itself is never
stored: `id` is the sha256 of the 256-bit random token held in the cookie.

Revision ID: 0002
Revises: 0001
"""

from __future__ import annotations

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

RUNTIME_ROLES = ("lumen_app", "lumen_worker", "lumen_admin")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE sessions (
          id text PRIMARY KEY,
          user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          kind text NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          last_seen_at timestamptz NOT NULL DEFAULT now(),
          expires_at timestamptz NOT NULL,
          data jsonb NOT NULL DEFAULT '{}'
        )
        """
    )
    op.execute("CREATE INDEX sessions_user ON sessions (user_id)")
    roles = ", ".join(f"'{role}'" for role in RUNTIME_ROLES)
    op.execute(
        f"""
        DO $$
        DECLARE r text;
        BEGIN
          FOREACH r IN ARRAY ARRAY[{roles}] LOOP
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = r) THEN
              EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE sessions TO %I', r);
            END IF;
          END LOOP;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS sessions")
