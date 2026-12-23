"""Web search providers (pilot part C1): `web_providers` (kind, settings, encrypted keys,
order, daily limit) and `web_provider_usage_daily` (calls and failures per provider per day,
for the quota and the portal).

Additive only. No row-level security: these tables hold no documents. Grants as for the AI
model tables (0008): chat answers (lumen_app) read providers and count usage.

Revision ID: 0023
Revises: 0022
"""

from __future__ import annotations

from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None

TABLES = ["web_providers", "web_provider_usage_daily"]  # dropped in reverse
RUNTIME_ROLES = ("lumen_app", "lumen_worker", "lumen_admin")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE web_providers (
          id uuid PRIMARY KEY,
          kind text NOT NULL
            CHECK (kind IN ('searxng','serper','jina','you','firecrawl','custom')),
          name text UNIQUE NOT NULL CHECK (name <> ''),
          enabled boolean NOT NULL DEFAULT true,
          priority int NOT NULL DEFAULT 100,
          daily_limit int CHECK (daily_limit IS NULL OR daily_limit >= 0),
          config jsonb NOT NULL DEFAULT '{}',
          secrets_enc bytea,
          created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE TABLE web_provider_usage_daily (
          day date NOT NULL,
          provider_id uuid NOT NULL REFERENCES web_providers(id) ON DELETE CASCADE,
          calls int NOT NULL DEFAULT 0,
          failures int NOT NULL DEFAULT 0,
          PRIMARY KEY (day, provider_id)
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
