"""Memory jobs (task 9.2, DESIGN §14.2): the daily `clean_memories` schedule (expiry) and
an index for it.

Revision ID: 0017
Revises: 0016
"""

from __future__ import annotations

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE INDEX memories_expires ON memories (expires_at)")
    op.execute(
        """
        INSERT INTO schedules (name, cron, kind, payload, next_run_at)
        VALUES ('clean_memories', '40 3 * * *', 'clean_memories', '{}',
                date_trunc('day', now()) + interval '1 day 3 hours 40 minutes')
        ON CONFLICT (name) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM schedules WHERE name = 'clean_memories'")
    op.execute("DELETE FROM jobs WHERE kind IN ('clean_memories', 'extract_memories')")
    op.execute("DROP INDEX IF EXISTS memories_expires")
