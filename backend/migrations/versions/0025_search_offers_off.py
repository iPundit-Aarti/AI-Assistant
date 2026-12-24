"""Search a website too (pilot): one boolean per conversation, set after the person said
"No thanks" twice, so the follow-up card is no longer offered there.

Revision ID: 0025
Revises: 0024
"""

from __future__ import annotations

from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE conversations ADD COLUMN search_offers_off boolean NOT NULL DEFAULT false"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE conversations DROP COLUMN search_offers_off")
