"""Add lifecycle metadata to private chat files.

Revision ID: 0021
Revises: 0020
"""

from __future__ import annotations

from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE chat_files ADD COLUMN expires_at timestamptz")
    op.execute("ALTER TABLE chat_files ADD COLUMN hash text")
    op.execute("ALTER TABLE chat_files ADD COLUMN status text")


def downgrade() -> None:
    op.execute("ALTER TABLE chat_files DROP COLUMN status")
    op.execute("ALTER TABLE chat_files DROP COLUMN hash")
    op.execute("ALTER TABLE chat_files DROP COLUMN expires_at")
