"""Make idempotency keys user-global across request paths.

Revision ID: 0006
Revises: 0005
"""
from alembic import op
from sqlalchemy import text

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    # Earlier revisions allowed the same user's key on different event paths.
    # Keep the earliest outcome as the canonical record; reservations and
    # bookings remain untouched, and subsequent reuse will conflict by hash.
    conn.execute(
        text(
            "DELETE FROM idempotency_records newer "
            "USING idempotency_records older "
            "WHERE newer.user_id = older.user_id "
            "AND newer.idempotency_key = older.idempotency_key "
            "AND newer.id > older.id"
        )
    )
    op.drop_constraint(
        "uq_idempotency_key_user_path", "idempotency_records", type_="unique"
    )
    op.create_unique_constraint(
        "uq_idempotency_key_user",
        "idempotency_records",
        ["idempotency_key", "user_id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_idempotency_key_user", "idempotency_records", type_="unique"
    )
    op.create_unique_constraint(
        "uq_idempotency_key_user_path",
        "idempotency_records",
        ["idempotency_key", "user_id", "request_path"],
    )
