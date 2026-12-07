"""Handover events (task 10.2, DESIGN §5.4, §15.1, §15.2).

`handover_events` exactly as §5.4: one row per handover step of a conversation
(`offered`, `requested`, `accepted`, `message`, `returned_to_bot`, `closed`, `no_agent`),
with the trigger's reason (`user_request`, `time_limit`, `low_confidence`, `thumbs_down`),
who did it and an optional note. The conversation's current state stays in
`conversations.state` (task 5.2); this table is its history, which the triggers read.
No row-level security (like `conversations`, checked in application code, §6.4).

Revision ID: 0013
Revises: 0012
"""

from __future__ import annotations

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

RUNTIME_ROLES = ("lumen_app", "lumen_worker", "lumen_admin")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE handover_events (
          id bigserial PRIMARY KEY,
          conversation_id uuid NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
          event text NOT NULL CHECK (event IN ('offered','requested','accepted','message',
                                               'returned_to_bot','closed','no_agent')),
          reason text CHECK (reason IN ('user_request','time_limit','low_confidence',
                                        'thumbs_down')),
          actor_id uuid,
          note text,
          created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX handover_events_conversation ON handover_events (conversation_id, id)")
    roles = ", ".join(f"'{role}'" for role in RUNTIME_ROLES)
    op.execute(
        f"""
        DO $$
        DECLARE r text;
        BEGIN
          FOREACH r IN ARRAY ARRAY[{roles}] LOOP
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = r) THEN
              EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE handover_events '
                             'TO %I', r);
              EXECUTE format('GRANT USAGE, SELECT ON SEQUENCE handover_events_id_seq TO %I', r);
            END IF;
          END LOOP;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS handover_events")
