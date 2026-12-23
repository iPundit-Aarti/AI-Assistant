"""Chat steps for website sources (pilot part B): choose Live or Indexed, change a website.

Revision ID: 0024
Revises: 0023
"""

from __future__ import annotations

from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None

OLD = """
          ('file_required','choose_type','choose_folder','choose_folder_name','choose_access',
           'choose_exclusions','review','confirmed','manage_sources','review_delete',
           'update_source','update_file_required','review_update','review_archive',
           'change_access','review_access','archive_processing','archive_failed',
           'older_files','all_sources',
           'complete','cancelled','expired')"""
NEW = OLD.replace(
    "'complete',",
    "'choose_website_mode','update_website','review_website_update',\n           'complete',",
)


def _set_states(states: str) -> None:
    op.execute(
        "ALTER TABLE source_import_actions DROP CONSTRAINT source_import_actions_status_check"
    )
    op.execute(
        "ALTER TABLE source_import_actions "
        f"ADD CONSTRAINT source_import_actions_status_check CHECK (status IN {states})"
    )


def upgrade() -> None:
    _set_states(NEW)


def downgrade() -> None:
    op.execute(
        "UPDATE source_import_actions SET status = 'cancelled' WHERE status IN "
        "('choose_website_mode','update_website','review_website_update')"
    )
    _set_states(OLD)
