"""Additional states for the existing chat source-action flow.

Revision ID: 0020
Revises: 0019
"""

from __future__ import annotations

from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE source_import_actions DROP CONSTRAINT source_import_actions_status_check"
    )
    op.execute(
        """
        ALTER TABLE source_import_actions
        ADD CONSTRAINT source_import_actions_status_check CHECK (status IN
          ('file_required','choose_type','choose_folder','choose_access',
           'choose_exclusions','review','confirmed','manage_sources','review_delete',
           'update_source','update_file_required','review_update','complete','cancelled',
           'expired'))
        """
    )
    op.execute("ALTER TABLE source_import_files ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE source_import_files FORCE ROW LEVEL SECURITY")
    op.execute("GRANT SELECT (id, action_id, position, status) ON source_import_files TO lumen_app")
    op.execute(
        """
        CREATE POLICY source_import_file_owner ON source_import_files
          FOR SELECT TO lumen_app
          USING (EXISTS (
            SELECT FROM source_import_actions a
            WHERE a.id = action_id
              AND a.user_id = nullif(current_setting('lumen.user_id', true), '')::uuid
          ))
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY source_import_file_owner ON source_import_files")
    op.execute(
        "REVOKE SELECT (id, action_id, position, status) ON source_import_files FROM lumen_app"
    )
    op.execute("ALTER TABLE source_import_files NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE source_import_files DISABLE ROW LEVEL SECURITY")
    op.execute(
        "ALTER TABLE source_import_actions DROP CONSTRAINT source_import_actions_status_check"
    )
    op.execute(
        """
        ALTER TABLE source_import_actions
        ADD CONSTRAINT source_import_actions_status_check CHECK (status IN
          ('file_required','choose_type','choose_access','choose_exclusions','review',
           'confirmed','complete','cancelled','expired'))
        """
    )
