"""Conversations (task 5.2): `conversations` and `messages` from DESIGN §5.4 and
`answer_traces` from §5.5, exactly as designed (per-message cost stays in the daily usage
table from task 5.1, decided 2026-12-04). Grants as in §5.6.

No row-level security: conversations and messages are protected in application code
(a user reads only their own, §6.4), with tests in the access leak suite (task 5.6).
`widget_id` gets its foreign key when the `widgets` table arrives (task 7.1).

Revision ID: 0009
Revises: 0008
"""

from __future__ import annotations

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

TABLES = ["conversations", "messages", "answer_traces"]  # dropped in reverse
RUNTIME_ROLES = ("lumen_app", "lumen_worker", "lumen_admin")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE conversations (
          id uuid PRIMARY KEY,
          user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          channel text NOT NULL CHECK (channel IN ('app','widget')),
          widget_id uuid,
          title text,
          state text NOT NULL DEFAULT 'bot'
            CHECK (state IN ('bot','waiting_for_agent','with_agent','closed')),
          agent_id uuid REFERENCES users(id),
          remember boolean NOT NULL DEFAULT true,
          started_at timestamptz NOT NULL DEFAULT now(),
          last_message_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX conversations_user ON conversations (user_id, last_message_at DESC)")
    op.execute(
        """
        CREATE TABLE messages (
          id uuid PRIMARY KEY,
          conversation_id uuid NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
          role text NOT NULL CHECK (role IN ('user','assistant','agent','system')),
          author_id uuid,
          content_enc bytea NOT NULL,
          attachments jsonb NOT NULL DEFAULT '[]',
          citations jsonb NOT NULL DEFAULT '[]',
          tool_calls jsonb NOT NULL DEFAULT '[]',
          confidence real,
          model text, tokens_in int, tokens_out int, latency_ms int,
          feedback smallint CHECK (feedback IN (-1, 1)),
          feedback_note text,
          created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX messages_conversation ON messages (conversation_id, created_at)")
    op.execute(
        """
        CREATE TABLE answer_traces (
          message_id uuid PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
          search_query_hash text,
          results jsonb NOT NULL,
          memory_ids uuid[],
          tool_names text[],
          timings jsonb NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    roles = ", ".join(f"'{role}'" for role in RUNTIME_ROLES)
    tables = ", ".join(TABLES)
    op.execute(
        f"""
        DO $$
        DECLARE r text;
        BEGIN
          FOREACH r IN ARRAY ARRAY[{roles}] LOOP
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = r) THEN
              EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE {tables} TO %I', r);
            END IF;
          END LOOP;
        END $$;
        """
    )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table}")
