"""Historically scope reservation idempotency_key to (user_id, event_id).

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-05

Problem in 0003: the unique constraint on reservations was
(user_id, idempotency_key) — user-global across all events.  This meant
that using the same idempotency key for a hold on event A and then for a
hold on event B would silently return the event A reservation instead of
rejecting with 409.

This historical change is retained as a secondary duplicate-hold safeguard.
The API's user-global idempotency policy is restored by migration 0006.

The idempotency_records key scope was subsequently changed in migration 0005
and restored to user-global scope in migration 0006.
"""
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(
        "uq_reservations_user_idempotency_key", "reservations", type_="unique"
    )
    op.create_unique_constraint(
        "uq_reservations_user_event_idempotency_key",
        "reservations",
        ["user_id", "event_id", "idempotency_key"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_reservations_user_event_idempotency_key", "reservations", type_="unique"
    )
    # Note: we do NOT restore the old (user_id, idempotency_key) constraint
    # because existing data may have same-key rows for different events, which
    # would violate that narrower constraint.  The column remains without
    # a unique constraint at that scope after downgrade.
    # In production, an explicit data migration would be required.
