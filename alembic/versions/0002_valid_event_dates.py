"""Align event date constraints between models and schema

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-05

Two fixes:
1. The 0001 migration never created the model's 'starts_at_sane' constraint
   (model/migration drift). Remove it anywhere it exists (conditional drop).
2. Replace it with a real business rule: whenever both start and end are
   set, ends_at must be strictly later than starts_at.

Raw SQL is used for the constraint DDL because Alembic re-applies the
metadata naming convention to constraint names passed to op.drop_constraint,
which would double the 'ck_events_' prefix.
"""
from alembic import op
from sqlalchemy import text

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    # 1. Remove the drifted constraint if it exists anywhere.
    conn.execute(
        text("ALTER TABLE events DROP CONSTRAINT IF EXISTS ck_events_starts_at_sane")
    )
    # 2. Add the real business rule.
    conn.execute(
        text(
            "ALTER TABLE events ADD CONSTRAINT ck_events_valid_dates "
            "CHECK (starts_at IS NULL OR ends_at IS NULL OR ends_at > starts_at)"
        )
    )
    # 3. Align reservations.status default with the model (server-side default).
    op.alter_column("reservations", "status", server_default="pending")


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        text("ALTER TABLE events DROP CONSTRAINT IF EXISTS ck_events_valid_dates")
    )
    op.alter_column("reservations", "status", server_default=None)
