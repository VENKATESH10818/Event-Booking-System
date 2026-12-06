"""Booking engine: idempotency constraints, idempotency_key on reservations

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-05

Changes:
1. Add unique constraint on idempotency_records(idempotency_key, user_id) so
   the database itself prevents duplicate records (the index alone does not
   enforce uniqueness with concurrent inserts).
2. Add request_hash column to idempotency_records for payload fingerprinting
   (allows detecting same-key-different-payload conflicts).
3. Add idempotency_key column to reservations so each hold is permanently
   linked to the idempotency key it was created with.  Unique constraint
   (user_id, idempotency_key) prevents duplicate holds for the same key.
"""
from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Add request_hash to idempotency_records (nullable for backward
    #    compatibility with existing rows; new code always provides it).
    op.add_column(
        "idempotency_records",
        sa.Column("request_hash", sa.String(length=64), nullable=True),
    )

    # 2. Replace the non-unique index with a real UNIQUE constraint.
    #    Drop the existing index first (PostgreSQL requires this).
    op.drop_index("ix_idempotency_key_user", table_name="idempotency_records")
    op.create_unique_constraint(
        "uq_idempotency_key_user",
        "idempotency_records",
        ["idempotency_key", "user_id"],
    )

    # 3. Add idempotency_key to reservations (nullable; set at hold creation).
    op.add_column(
        "reservations",
        sa.Column("idempotency_key", sa.String(length=100), nullable=True),
    )
    # Unique per user: same key cannot create two holds for the same user.
    op.create_unique_constraint(
        "uq_reservations_user_idempotency_key",
        "reservations",
        ["user_id", "idempotency_key"],
    )


def downgrade() -> None:
    from sqlalchemy import text as sa_text
    conn = op.get_bind()

    # Drop whichever reservation idempotency constraint currently exists.
    conn.execute(sa_text(
        "ALTER TABLE reservations "
        "DROP CONSTRAINT IF EXISTS uq_reservations_user_event_idempotency_key"
    ))
    conn.execute(sa_text(
        "ALTER TABLE reservations "
        "DROP CONSTRAINT IF EXISTS uq_reservations_user_idempotency_key"
    ))
    op.drop_column("reservations", "idempotency_key")

    # Drop whichever idempotency_records constraint currently exists.
    conn.execute(sa_text(
        "ALTER TABLE idempotency_records "
        "DROP CONSTRAINT IF EXISTS uq_idempotency_key_user_path"
    ))
    conn.execute(sa_text(
        "ALTER TABLE idempotency_records "
        "DROP CONSTRAINT IF EXISTS uq_idempotency_key_user"
    ))
    op.create_index(
        "ix_idempotency_key_user",
        "idempotency_records",
        ["idempotency_key", "user_id"],
    )
    op.drop_column("idempotency_records", "request_hash")
