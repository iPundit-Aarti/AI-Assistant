"""Admin chat source imports and conversation summaries.

Revision ID: 0015
Revises: 0014
"""

from __future__ import annotations

from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE conversations ADD COLUMN summary_enc bytea")
    op.execute(
        "ALTER TABLE personal.datasets ADD COLUMN audience_columns jsonb "
        "NOT NULL DEFAULT '{}'::jsonb"
    )
    op.execute(
        """
        CREATE TABLE source_import_actions (
          id uuid PRIMARY KEY,
          user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          conversation_id uuid NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
          status text NOT NULL CHECK (status IN
            ('file_required','choose_type','choose_access','choose_exclusions','review',
             'confirmed','complete','cancelled','expired')),
          payload_enc bytea NOT NULL,
          file_enc bytea,
          expires_at timestamptz NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          confirmed_at timestamptz,
          review_hash text
        )
        """
    )
    op.execute(
        "CREATE INDEX source_import_actions_expiry ON source_import_actions (expires_at) "
        "WHERE status NOT IN ('complete','cancelled','expired')"
    )
    op.execute(
        "ALTER TABLE messages ADD COLUMN source_action_id uuid UNIQUE "
        "REFERENCES source_import_actions(id) ON DELETE CASCADE"
    )
    op.execute("ALTER TABLE source_import_actions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE source_import_actions FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'lumen_app') THEN
            GRANT SELECT ON source_import_actions TO lumen_app;
            CREATE POLICY source_import_action_owner ON source_import_actions
              FOR SELECT TO lumen_app
              USING (user_id = nullif(current_setting('lumen.user_id', true), '')::uuid);
          END IF;
          IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'lumen_admin') THEN
            GRANT SELECT, INSERT, UPDATE, DELETE ON source_import_actions TO lumen_admin;
          END IF;
          IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'lumen_worker') THEN
            GRANT SELECT, UPDATE ON source_import_actions TO lumen_worker;
          END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE messages DROP COLUMN IF EXISTS source_action_id")
    op.execute("DROP TABLE IF EXISTS source_import_actions")
    op.execute("ALTER TABLE personal.datasets DROP COLUMN IF EXISTS audience_columns")
    op.execute("ALTER TABLE conversations DROP COLUMN IF EXISTS summary_enc")
