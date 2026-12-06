"""Scope idempotency_records uniqueness to include request_path

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-05

Problem in 0003/0004: idempotency_records had a UNIQUE constraint on
(idempotency_key, user_id) only.  When a user reused the same key on a
different event, the idempotency record INSERT for event B would fire the
constraint (finding event A's record), and the IntegrityError handler
would return event A's reservation — wrong behaviour.

Fix: change the unique constraint to (idempotency_key, user_id, request_path).
The request_path already embeds the event_id (e.g.
"POST /api/v1/events/42/reservations"), so records for different events
are naturally distinct.

This is consistent with the lookup query in create_hold which already
filters on request_path.
"""
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    from sqlalchemy import text
    conn = op.get_bind()
    # Drop the old constraint if it exists (may already be gone if downgrade
    # was run without fully restoring it, or if 0005 was partially applied).
    conn.execute(text(
        "ALTER TABLE idempotency_records "
        "DROP CONSTRAINT IF EXISTS uq_idempotency_key_user"
    ))
    op.create_unique_constraint(
        "uq_idempotency_key_user_path",
        "idempotency_records",
        ["idempotency_key", "user_id", "request_path"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_idempotency_key_user_path", "idempotency_records", type_="unique"
    )
    # Note: we do NOT restore the old (idempotency_key, user_id) constraint
    # because test data may contain same-key rows for different events, which
    # would violate that constraint.  The table remains without a unique
    # constraint on idempotency records at this scope after downgrade.
    # In production, an explicit data cleanup would be required before
    # recreating the narrower constraint.
