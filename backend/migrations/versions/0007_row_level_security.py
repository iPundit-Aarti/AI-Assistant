"""Row-level security on chunks and documents (task 4.3): the policies of DESIGN §6.4,
lock 2. Security critical.

`lumen_app` reads only rows whose access shares a principal with `lumen.principals`
(set by `user_session` for one transaction); with no setting it sees nothing. It has no
write policy, so it can't change these tables. `lumen_worker` and `lumen_admin` have
BYPASSRLS (§5.6). FORCE makes the rules apply to the owner (`lumen_migrator`) too.
The policies for `personal.records` and `memories` come with those tables.

If the `lumen_app` role doesn't exist (an install on one existing login), no policy is
created: that login then sees nothing unless it can bypass row-level security, and
`lumen doctor` says so.

Revision ID: 0007
Revises: 0006
"""

from __future__ import annotations

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

TABLES = ("chunks", "documents")
PRINCIPALS = "coalesce(current_setting('lumen.principals', true), '{}')::text[]"


def upgrade() -> None:
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        DO $$
        BEGIN
          IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'lumen_app') THEN
            CREATE POLICY chunks_visible ON chunks FOR SELECT TO lumen_app
              USING (access && {PRINCIPALS});
            CREATE POLICY documents_visible ON documents FOR SELECT TO lumen_app
              USING (coalesce(access_override, access) && {PRINCIPALS});
          END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS chunks_visible ON chunks")
    op.execute("DROP POLICY IF EXISTS documents_visible ON documents")
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
