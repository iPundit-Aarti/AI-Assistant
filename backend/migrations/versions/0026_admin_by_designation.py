"""Admin by portal designation (pilot, 2026-12-24): marks admins that widget sign-in made
from the host token's `designation`, so it may take admin away again when the designation
changes. Admins made by hand keep `false` and are never changed by sign-in.

Revision ID: 0026
Revises: 0025
"""

from __future__ import annotations

from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE users ADD COLUMN admin_by_designation boolean NOT NULL DEFAULT false")


def downgrade() -> None:
    op.execute("ALTER TABLE users DROP COLUMN admin_by_designation")
