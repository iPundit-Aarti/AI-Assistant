"""Personal datasets (task 4.5, DESIGN §5.3, §6.4): the `personal` schema with
`datasets`, `records` and `unmatched_rows`. Security critical.

Personal records are never embedded and never in `chunks` (AGENTS §2 rule 2). Each row
is stored encrypted (`data_enc`, the `personal` data key).

Row-level security (lock 2, §6.4): `lumen_app` reads only the records it owns
(`owner_user_id = lumen.user_id`, set by `user_session`); with no setting it reads
nothing, and it can't write. `lumen_worker` (SQL dataset sync) and `lumen_admin` (portal
imports, and later `lookup_person_record`) bypass row-level security (§5.6).
`lumen_app` may also read `datasets` (their names, descriptions and fields tell the AI
model when to use them) but never `unmatched_rows`.

Differences from §5.3, decided by the developer on 2026-12-04: `datasets.key_column`
names the column whose value is a row's `source_key` for uploaded CSV/XLSX files (SQL
datasets use their source's primary-key column), so a person may have several rows;
`unmatched_rows.dataset_id` references its dataset (deleted with it); a SQL source feeds
at most one dataset, which is deleted with the source (like its documents); `created_at`
and `last_import_at` on datasets for the portal.

Revision ID: 0011
Revises: 0010
"""

from __future__ import annotations

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

RUNTIME_ROLES = ("lumen_app", "lumen_worker", "lumen_admin")
USER_ID = "nullif(current_setting('lumen.user_id', true), '')::uuid"
WRITABLE = "personal.datasets, personal.records, personal.unmatched_rows"


def upgrade() -> None:
    op.execute("CREATE SCHEMA personal")
    op.execute(
        """
        CREATE TABLE personal.datasets (
          id uuid PRIMARY KEY,
          name text UNIQUE NOT NULL,
          description text NOT NULL,
          connector_id uuid UNIQUE REFERENCES connectors(id) ON DELETE CASCADE,
          owner_match_column text NOT NULL,
          key_column text,
          fields jsonb NOT NULL,
          admin_roles text[] NOT NULL DEFAULT '{}',
          created_at timestamptz NOT NULL DEFAULT now(),
          last_import_at timestamptz
        )
        """
    )
    op.execute(
        """
        CREATE TABLE personal.records (
          id uuid PRIMARY KEY,
          dataset_id uuid NOT NULL REFERENCES personal.datasets(id) ON DELETE CASCADE,
          owner_user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          source_key text NOT NULL,
          data_enc bytea NOT NULL,
          updated_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (dataset_id, source_key)
        )
        """
    )
    op.execute("CREATE INDEX records_owner_dataset ON personal.records (owner_user_id, dataset_id)")
    op.execute(
        """
        CREATE TABLE personal.unmatched_rows (
          dataset_id uuid NOT NULL REFERENCES personal.datasets(id) ON DELETE CASCADE,
          source_key text NOT NULL,
          owner_value_hash text NOT NULL,
          seen_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (dataset_id, source_key)
        )
        """
    )
    op.execute("ALTER TABLE personal.records ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE personal.records FORCE ROW LEVEL SECURITY")
    roles = ", ".join(f"'{role}'" for role in RUNTIME_ROLES)
    op.execute(
        f"""
        DO $$
        DECLARE r text;
        BEGIN
          FOREACH r IN ARRAY ARRAY[{roles}] LOOP
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = r) THEN
              EXECUTE format('GRANT USAGE ON SCHEMA personal TO %I', r);
              IF r = 'lumen_app' THEN
                EXECUTE format('GRANT SELECT ON personal.datasets, personal.records TO %I', r);
              ELSE
                EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON {WRITABLE} TO %I', r);
              END IF;
            END IF;
          END LOOP;
          IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'lumen_app') THEN
            CREATE POLICY own_records ON personal.records FOR SELECT TO lumen_app
              USING (owner_user_id = {USER_ID});
          END IF;
        END $$;
        """  # noqa: S608 (fixed role and table names, no input)
    )


def downgrade() -> None:
    op.execute("DROP SCHEMA IF EXISTS personal CASCADE")
