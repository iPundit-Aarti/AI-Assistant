"""Widgets and widget sign-in (task 7.2, DESIGN §5.5, §16.2). Security critical.

- `widgets` exactly as §5.5 (plus `created_at`): allowed sites, the signing secret
  (encrypted with the `secrets` key), anonymous visitors on or off, appearance and
  behaviour (`behaviour.auto_create_users`; greeting and the rest come with 7.3).
- `widget_token_uses`: the `jti` of every host token already used, kept 10 minutes, so a
  token works only once (§16.2 step 3).
- `users.kind`: `person`, or `anonymous` for a widget's anonymous visitor (hidden visitor
  accounts, decided by the developer on 2026-12-05). A visitor's principals are only
  `public`, it has no password and is never listed as a person.
- `conversations.widget_id` gets its foreign key (task 5.2's note).

Revision ID: 0012
Revises: 0011
"""

from __future__ import annotations

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

TABLES = ["widgets", "widget_token_uses"]  # dropped in reverse
RUNTIME_ROLES = ("lumen_app", "lumen_worker", "lumen_admin")


def upgrade() -> None:
    op.execute(
        "ALTER TABLE users ADD COLUMN kind text NOT NULL DEFAULT 'person' "
        "CHECK (kind IN ('person','anonymous'))"
    )
    op.execute(
        """
        CREATE TABLE widgets (
          id uuid PRIMARY KEY,
          name text NOT NULL,
          allowed_origins text[] NOT NULL,
          signing_secret_enc bytea NOT NULL,
          allow_anonymous boolean NOT NULL DEFAULT false,
          appearance jsonb NOT NULL DEFAULT '{}',
          behaviour jsonb NOT NULL DEFAULT '{}',
          model_profile_id uuid REFERENCES model_profiles(id) ON DELETE SET NULL,
          created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE TABLE widget_token_uses (
          widget_id uuid NOT NULL REFERENCES widgets(id) ON DELETE CASCADE,
          jti text NOT NULL,
          used_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (widget_id, jti)
        )
        """
    )
    op.execute("CREATE INDEX widget_token_uses_used_at ON widget_token_uses (used_at)")
    op.execute(
        "ALTER TABLE conversations ADD CONSTRAINT conversations_widget_id_fkey "
        "FOREIGN KEY (widget_id) REFERENCES widgets(id) ON DELETE SET NULL"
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
    op.execute("ALTER TABLE conversations DROP CONSTRAINT IF EXISTS conversations_widget_id_fkey")
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table}")
    op.execute("DELETE FROM users WHERE kind = 'anonymous'")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS kind")
