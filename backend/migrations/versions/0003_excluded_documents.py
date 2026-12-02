"""Documents can be `excluded` (task 2.2, decided by the developer on 2026-12-02): the
reviewer's "Exclude (never index)" choice (DESIGN §8.4) and the documents "exclude"
action. An excluded document has no chunks and stays excluded when the same file is
uploaded again, until an admin includes it again.

Revision ID: 0003
Revises: 0002
"""

from __future__ import annotations

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

OLD = "('queued','processing','indexed','held','failed','deleted')"
NEW = "('queued','processing','indexed','held','failed','deleted','excluded')"


def upgrade() -> None:
    op.execute("ALTER TABLE documents DROP CONSTRAINT documents_status_check")
    op.execute(
        f"ALTER TABLE documents ADD CONSTRAINT documents_status_check CHECK (status IN {NEW})"
    )


def downgrade() -> None:
    op.execute("UPDATE documents SET status = 'deleted' WHERE status = 'excluded'")
    op.execute("ALTER TABLE documents DROP CONSTRAINT documents_status_check")
    op.execute(
        f"ALTER TABLE documents ADD CONSTRAINT documents_status_check CHECK (status IN {OLD})"
    )
