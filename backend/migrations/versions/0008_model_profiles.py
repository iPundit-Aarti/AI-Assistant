"""AI models (task 5.1): `model_providers` and `model_profiles` from DESIGN §5.5, and
`model_usage_daily` for the usage page (§12: token usage and cost summed per day).

Differences from §5.5, decided by the developer on 2026-12-04:
- A model in a profile is written `<provider name>:<LiteLLM model>`, e.g.
  `Azure prod:azure/gpt-4o`, so each model (chat, fallbacks, helper, vision) can use a
  different provider. Provider names are therefore unique and contain no ":".
- At most one profile is the default.

Grants as in §5.6. No row-level security: these tables hold no documents.

Revision ID: 0008
Revises: 0007
"""

from __future__ import annotations

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

TABLES = ["model_providers", "model_profiles", "model_usage_daily"]  # dropped in reverse
RUNTIME_ROLES = ("lumen_app", "lumen_worker", "lumen_admin")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE model_providers (
          id uuid PRIMARY KEY,
          kind text NOT NULL,
          name text UNIQUE NOT NULL CHECK (name <> '' AND position(':' in name) = 0),
          config jsonb NOT NULL DEFAULT '{}',
          secrets_enc bytea
        )
        """
    )
    op.execute(
        """
        CREATE TABLE model_profiles (
          id uuid PRIMARY KEY,
          name text UNIQUE NOT NULL,
          chat_model text NOT NULL,
          fallback_models text[] NOT NULL DEFAULT '{}',
          helper_model text NOT NULL,
          vision_model text,
          temperature real NOT NULL DEFAULT 0.2,
          max_answer_tokens int NOT NULL DEFAULT 1200,
          capabilities jsonb NOT NULL DEFAULT '{}',
          is_default boolean NOT NULL DEFAULT false
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX model_profiles_one_default ON model_profiles (is_default) "
        "WHERE is_default"
    )
    op.execute(
        """
        CREATE TABLE model_usage_daily (
          day date NOT NULL,
          model text NOT NULL,
          calls int NOT NULL DEFAULT 0,
          tokens_in bigint NOT NULL DEFAULT 0,
          tokens_out bigint NOT NULL DEFAULT 0,
          cost_usd numeric(14, 6) NOT NULL DEFAULT 0,
          unpriced_calls int NOT NULL DEFAULT 0,
          PRIMARY KEY (day, model)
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
