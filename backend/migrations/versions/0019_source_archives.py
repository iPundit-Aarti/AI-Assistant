"""System archive folder, archived source metadata, and source-action states.

Revision ID: 0019
Revises: 0018
"""

from __future__ import annotations

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE source_folders ADD COLUMN is_system boolean NOT NULL DEFAULT false")
    op.execute(
        """
        CREATE TABLE source_archives (
          id uuid PRIMARY KEY,
          original_document_id uuid NOT NULL,
          name text NOT NULL,
          original_folder text NOT NULL DEFAULT '',
          audience_label text NOT NULL,
          size_bytes bigint NOT NULL CHECK (size_bytes >= 0),
          hash text,
          file_path text,
          archived_by uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          archived_at timestamptz NOT NULL DEFAULT now(),
          status text NOT NULL DEFAULT 'ready'
            CHECK (status IN ('processing','ready','failed'))
        )
        """
    )
    op.execute("CREATE INDEX source_archives_recent ON source_archives (archived_at DESC, id)")
    op.execute(
        "ALTER TABLE source_import_actions DROP CONSTRAINT source_import_actions_status_check"
    )
    op.execute(
        """
        ALTER TABLE source_import_actions
        ADD CONSTRAINT source_import_actions_status_check CHECK (status IN
          ('file_required','choose_type','choose_folder','choose_folder_name','choose_access',
           'choose_exclusions','review','confirmed','manage_sources','review_delete',
           'update_source','update_file_required','review_update','review_archive',
           'change_access','review_access','archive_processing','archive_failed',
           'older_files','all_sources',
           'complete','cancelled','expired'))
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'lumen_admin') THEN
            GRANT SELECT, INSERT, UPDATE, DELETE ON source_archives TO lumen_admin;
          END IF;
          IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'lumen_worker') THEN
            GRANT SELECT, INSERT, UPDATE, DELETE ON source_archives TO lumen_worker;
          END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS source_archives")
    op.execute("ALTER TABLE source_folders DROP COLUMN IF EXISTS is_system")
    op.execute(
        "ALTER TABLE source_import_actions DROP CONSTRAINT source_import_actions_status_check"
    )
    op.execute(
        """
        ALTER TABLE source_import_actions
        ADD CONSTRAINT source_import_actions_status_check CHECK (status IN
          ('file_required','choose_type','choose_folder','choose_folder_name','choose_access',
           'choose_exclusions','review','confirmed','manage_sources','review_delete',
           'update_source','update_file_required','review_update','complete','cancelled',
           'expired'))
        """
    )
