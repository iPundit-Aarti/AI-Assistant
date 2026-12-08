"""Agent console (task 10.3, DESIGN §15.3).

- `users.agent_status`: `available` or `away` (default). An agent sets it in the console;
  it is kept in the database so it survives a reload and works with several API
  processes (decided by the developer, 2026-12-08).
- `conversations.agent_notes_enc`: the agents' shared notes on a conversation, encrypted
  with the `messages` data key like the messages themselves (notes can hold personal
  data; decided by the developer, 2026-12-08).

Revision ID: 0014
Revises: 0013
"""

from __future__ import annotations

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE users ADD COLUMN agent_status text NOT NULL DEFAULT 'away' "
        "CHECK (agent_status IN ('available','away'))"
    )
    op.execute("ALTER TABLE conversations ADD COLUMN agent_notes_enc bytea")


def downgrade() -> None:
    op.execute("ALTER TABLE conversations DROP COLUMN IF EXISTS agent_notes_enc")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS agent_status")
