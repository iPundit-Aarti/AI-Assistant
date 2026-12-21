"""Document folders and multi-file chat source-import batches.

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
    op.execute(
        """
        CREATE TABLE source_folders (
          id uuid PRIMARY KEY,
          name text NOT NULL CHECK (length(name) BETWEEN 1 AND 100)
            CHECK (position('/' in name) = 0 AND position(chr(92) in name) = 0),
          audience text[] NOT NULL,
          created_by uuid REFERENCES users(id) ON DELETE SET NULL,
          created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX source_folders_name_ci ON source_folders (lower(name))")
    op.execute(
        "ALTER TABLE documents ADD COLUMN folder_id uuid "
        "REFERENCES source_folders(id) ON DELETE SET NULL"
    )
    op.execute("CREATE INDEX documents_folder ON documents (folder_id)")
    op.execute(
        """
        CREATE TABLE source_import_files (
          id uuid PRIMARY KEY,
          action_id uuid NOT NULL REFERENCES source_import_actions(id) ON DELETE CASCADE,
          position smallint NOT NULL CHECK (position BETWEEN 1 AND 10),
          name text NOT NULL,
          mime_type text NOT NULL,
          size_bytes bigint NOT NULL CHECK (size_bytes > 0),
          content_enc bytea NOT NULL,
          details jsonb NOT NULL DEFAULT '{}'::jsonb,
          status text NOT NULL DEFAULT 'pending'
            CHECK (status IN ('pending','waiting','indexing','indexed','failed')),
          document_id uuid REFERENCES documents(id) ON DELETE SET NULL,
          UNIQUE (action_id, position)
        )
        """
    )
    op.execute(
        "CREATE INDEX source_import_files_action ON source_import_files (action_id, position)"
    )
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'lumen_admin') THEN
            GRANT SELECT, INSERT, UPDATE, DELETE ON source_folders TO lumen_admin;
            GRANT SELECT, INSERT, UPDATE, DELETE ON source_import_files TO lumen_admin;
          END IF;
          IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'lumen_worker') THEN
            GRANT SELECT ON source_folders TO lumen_worker;
            GRANT SELECT, DELETE, UPDATE ON source_import_files TO lumen_worker;
          END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS source_import_files")
    op.execute("ALTER TABLE documents DROP COLUMN IF EXISTS folder_id")
    op.execute("DROP TABLE IF EXISTS source_folders")
