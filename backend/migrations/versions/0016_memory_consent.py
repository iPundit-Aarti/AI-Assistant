"""Consent and memories (task 9.1, DESIGN §5.4, §6.4, §14.1).

`consents` exactly as §5.4: one row per person and category (`preferences`,
`work_context`), whether it was granted and for which version of the memory policy text.

`memories` exactly as §5.4, with the row-level security policy of §6.4: `lumen_app` sees
and changes only the rows of the person in `lumen.user_id` (set by `user_session`); with
no setting it sees nothing. Task 9.1 lists, deletes and exports them; task 9.2 adds the
job that creates them and recall. `lumen_worker` and `lumen_admin` bypass row-level
security (§5.6). Content is encrypted with the `messages` data key.

Revision ID: 0016
Revises: 0015
"""

from __future__ import annotations

from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

RUNTIME_ROLES = ("lumen_app", "lumen_worker", "lumen_admin")
USER_ID = "nullif(current_setting('lumen.user_id', true), '')::uuid"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE consents (
          user_id uuid REFERENCES users(id) ON DELETE CASCADE,
          category text NOT NULL CHECK (category IN ('preferences','work_context')),
          granted boolean NOT NULL,
          policy_version text NOT NULL,
          updated_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (user_id, category)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE memories (
          id uuid PRIMARY KEY,
          user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          category text NOT NULL,
          content_enc bytea NOT NULL,
          embedding halfvec(1024),
          needs_access text[],
          source_conversation_id uuid,
          created_at timestamptz NOT NULL DEFAULT now(),
          last_used_at timestamptz,
          expires_at timestamptz NOT NULL
        )
        """
    )
    op.execute("CREATE INDEX memories_user ON memories (user_id, created_at)")
    op.execute("ALTER TABLE memories ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE memories FORCE ROW LEVEL SECURITY")
    roles = ", ".join(f"'{role}'" for role in RUNTIME_ROLES)
    op.execute(
        f"""
        DO $$
        DECLARE r text;
        BEGIN
          FOREACH r IN ARRAY ARRAY[{roles}] LOOP
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = r) THEN
              EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE consents, memories '
                             'TO %I', r);
            END IF;
          END LOOP;
          IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'lumen_app') THEN
            CREATE POLICY own_memories ON memories FOR ALL TO lumen_app
              USING (user_id = {USER_ID});
          END IF;
        END $$;
        """  # noqa: S608 (fixed role and table names, no input)
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS memories")
    op.execute("DROP TABLE IF EXISTS consents")
