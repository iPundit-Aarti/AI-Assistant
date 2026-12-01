"""Core schema: users, settings, connectors, access_rules, documents, chunks, jobs,
schedules, audit_log (task 1.1). SQL as in DESIGN §5.1, §5.2, §5.5 and §7; grants as
in §5.6. Runs as lumen_migrator, which then owns every table.

Revision ID: 0001
Revises:
"""

from __future__ import annotations

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

TABLES = [  # creation order; dropped in reverse
    "users", "settings", "connectors", "access_rules", "documents", "chunks",
    "jobs", "schedules", "audit_log",
]  # fmt: skip
RUNTIME_ROLES = ("lumen_app", "lumen_worker", "lumen_admin")


def grant(privileges: str, objects: str) -> None:
    """GRANT to each runtime role that exists (a single-user development database has none)."""
    roles = ", ".join(f"'{role}'" for role in RUNTIME_ROLES)
    op.execute(
        f"""
        DO $$
        DECLARE r text;
        BEGIN
          FOREACH r IN ARRAY ARRAY[{roles}] LOOP
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = r) THEN
              EXECUTE format('GRANT {privileges} ON {objects} TO %I', r);
            END IF;
          END LOOP;
        END $$;
        """
    )


def run(block: str) -> None:
    """Run each statement of a SQL block separately (asyncpg takes one statement at a time).
    The blocks below contain no semicolons inside statements."""
    for statement in block.split(";"):
        if statement.strip():
            op.execute(statement)


def upgrade() -> None:
    # The superuser turns these on in `lumen init --admin-url`; harmless if already on.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS citext")

    # §5.1 People and settings
    run(
        """
        CREATE TABLE users (
          id uuid PRIMARY KEY,
          email citext UNIQUE NOT NULL,
          display_name text,
          external_id text UNIQUE,
          password_hash text,
          status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','suspended','deleted')),
          is_admin boolean NOT NULL DEFAULT false,
          is_agent boolean NOT NULL DEFAULT false,
          created_at timestamptz NOT NULL DEFAULT now(),
          last_login_at timestamptz
        );
        CREATE TABLE settings (
          key text PRIMARY KEY,
          value jsonb NOT NULL,
          updated_by uuid,
          updated_at timestamptz NOT NULL DEFAULT now()
        );
        """
    )

    # §5.2 Sources, documents and chunks
    run(
        """
        CREATE TABLE connectors (
          id uuid PRIMARY KEY,
          type text NOT NULL,
          name text NOT NULL,
          config jsonb NOT NULL,
          secrets_enc bytea,
          access_mode text NOT NULL DEFAULT 'portal_roles'
            CHECK (access_mode IN ('portal_roles','source_permissions')),
          default_access text[] NOT NULL DEFAULT '{everyone}',
          pii_policy text NOT NULL DEFAULT 'review'
            CHECK (pii_policy IN ('review','redact','allow')),
          schedule text,
          enabled boolean NOT NULL DEFAULT true,
          cursor jsonb,
          last_sync_at timestamptz,
          last_permission_sync_at timestamptz,
          created_by uuid,
          created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE TABLE access_rules (
          id uuid PRIMARY KEY,
          connector_id uuid NOT NULL REFERENCES connectors(id) ON DELETE CASCADE,
          path_prefix text NOT NULL,
          access text[] NOT NULL,
          UNIQUE (connector_id, path_prefix)
        );
        CREATE TABLE documents (
          id uuid PRIMARY KEY,
          connector_id uuid NOT NULL REFERENCES connectors(id) ON DELETE CASCADE,
          external_id text NOT NULL,
          path text,
          url text,
          title text NOT NULL,
          mime_type text,
          content_hash text,
          source_updated_at timestamptz,
          access text[] NOT NULL,
          access_source jsonb,
          access_override text[],
          pii_status text NOT NULL DEFAULT 'pending'
            CHECK (pii_status IN ('pending','clean','redacted','held','approved')),
          pii_findings jsonb,
          status text NOT NULL DEFAULT 'queued'
            CHECK (status IN ('queued','processing','indexed','held','failed','deleted')),
          error text,
          file_path text,
          size_bytes bigint,
          version int NOT NULL DEFAULT 0,
          indexed_at timestamptz,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (connector_id, external_id)
        );
        CREATE INDEX documents_access ON documents USING gin (access);
        CREATE INDEX documents_status ON documents (connector_id, status);
        CREATE TABLE chunks (
          id uuid PRIMARY KEY,
          document_id uuid NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
          position int NOT NULL,
          heading text,
          page int,
          text text NOT NULL,
          token_count int NOT NULL,
          access text[] NOT NULL,
          search_text tsvector GENERATED ALWAYS AS
            (to_tsvector('english', coalesce(heading,'') || ' ' || text)) STORED,
          embedding halfvec(1024)
        );
        CREATE INDEX chunks_access ON chunks USING gin (access);
        CREATE INDEX chunks_search_text ON chunks USING gin (search_text);
        CREATE INDEX chunks_embedding ON chunks USING hnsw (embedding halfvec_cosine_ops)
          WITH (m = 16, ef_construction = 64);
        CREATE INDEX chunks_document ON chunks (document_id, position);
        """
    )

    # §7 Background jobs
    run(
        """
        CREATE TABLE jobs (
          id bigserial PRIMARY KEY,
          kind text NOT NULL,
          payload jsonb NOT NULL,
          priority int NOT NULL DEFAULT 0,
          status text NOT NULL DEFAULT 'queued'
            CHECK (status IN ('queued','running','done','failed')),
          attempts int NOT NULL DEFAULT 0,
          max_attempts int NOT NULL DEFAULT 5,
          run_after timestamptz NOT NULL DEFAULT now(),
          locked_by text,
          locked_at timestamptz,
          last_error text,
          unique_key text,
          created_at timestamptz NOT NULL DEFAULT now(),
          finished_at timestamptz
        );
        CREATE INDEX jobs_ready ON jobs (priority DESC, id) WHERE status = 'queued';
        CREATE UNIQUE INDEX jobs_unique_active ON jobs (unique_key)
          WHERE status IN ('queued','running') AND unique_key IS NOT NULL;
        CREATE TABLE schedules (
          name text PRIMARY KEY,
          cron text NOT NULL,
          kind text NOT NULL,
          payload jsonb NOT NULL,
          next_run_at timestamptz NOT NULL,
          enabled boolean NOT NULL DEFAULT true
        );
        """
    )

    # §5.5 Audit log
    run(
        """
        CREATE TABLE audit_log (
          id bigserial PRIMARY KEY,
          at timestamptz NOT NULL DEFAULT now(),
          actor_id uuid,
          action text NOT NULL,
          target text,
          details jsonb NOT NULL DEFAULT '{}'
        );
        CREATE INDEX audit_log_at_idx ON audit_log (at);
        """
    )

    # §5.6 Grants. The runtime roles read and write the tables, but may only add and read
    # audit_log rows (§5.5): no UPDATE, DELETE or TRUNCATE.
    for table in TABLES:
        if table != "audit_log":
            grant("SELECT, INSERT, UPDATE, DELETE", f"TABLE {table}")
    grant("SELECT, INSERT", "TABLE audit_log")
    grant("USAGE, SELECT", "SEQUENCE jobs_id_seq")
    grant("USAGE, SELECT", "SEQUENCE audit_log_id_seq")


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
