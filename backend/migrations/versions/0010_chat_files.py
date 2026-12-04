"""Files and images in chat (task 5.4): `chat_files` and `chat_file_chunks` from DESIGN
§5.4, and the daily schedule of the `clean_chat_files` job (§11: chat files are deleted
30 days after the conversation's last message, `retention.chat_files_days`).

Differences from §5.4, decided by the developer on 2026-12-04: chat documents are screened
for personal data and the text kept; `has_personal_data` and `pii_findings` (counts per
type, never values) record the result, so later features (memory) can skip such files.

No row-level security: chat files are read only through their conversation, which is
checked to belong to the person in application code (§6.4). Grants as in §5.6.

Revision ID: 0010
Revises: 0009
"""

from __future__ import annotations

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

TABLES = ["chat_files", "chat_file_chunks"]  # dropped in reverse
RUNTIME_ROLES = ("lumen_app", "lumen_worker", "lumen_admin")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE chat_files (
          id uuid PRIMARY KEY,
          conversation_id uuid NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
          user_id uuid NOT NULL,
          name text NOT NULL, mime_type text NOT NULL, size_bytes bigint NOT NULL,
          file_path text NOT NULL,
          extracted_text_enc bytea,
          has_personal_data boolean NOT NULL DEFAULT false,
          pii_findings jsonb NOT NULL DEFAULT '{}',
          created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX chat_files_conversation ON chat_files (conversation_id)")
    op.execute(
        """
        CREATE TABLE chat_file_chunks (
          id uuid PRIMARY KEY,
          chat_file_id uuid NOT NULL REFERENCES chat_files(id) ON DELETE CASCADE,
          conversation_id uuid NOT NULL,
          position int NOT NULL,
          text_enc bytea NOT NULL,
          embedding halfvec(1024)
        )
        """
    )
    op.execute("CREATE INDEX chat_file_chunks_conversation ON chat_file_chunks (conversation_id)")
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
    op.execute(
        """
        INSERT INTO schedules (name, cron, kind, payload, next_run_at)
        VALUES ('clean_chat_files', '20 3 * * *', 'clean_chat_files', '{}',
                date_trunc('day', now()) + interval '1 day 3 hours 20 minutes')
        ON CONFLICT (name) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM schedules WHERE name = 'clean_chat_files'")
    op.execute("DELETE FROM jobs WHERE kind = 'clean_chat_files'")
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table}")
