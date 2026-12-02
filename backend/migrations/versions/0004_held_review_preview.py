"""Store a capped encrypted excerpt while a document is held for review.

Revision ID: 0004
Revises: 0003
"""

from __future__ import annotations

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE documents ADD COLUMN review_preview_enc bytea")


def downgrade() -> None:
    op.execute("ALTER TABLE documents DROP COLUMN review_preview_enc")
