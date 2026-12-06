"""Scope reservation idempotency_key uniqueness to (user_id, event_id)

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-05

Problem in 0003: the unique constraint on reservations was
(user_id, idempotency_key) — user-global across all events.  This meant
that using the same idempotency key for a hold on event A and then for a
hold on event B would silently return the event A reservation instead of
rejecting with 409.

Fix: change the constraint to (user_id, event_id, idempotency_key) so that
idempotency is correctly scoped per event.  The same key on the same event
still returns the original reservation; the same key on a different event is
treated as a new, independent operation.

The idempotency_records table is unaffected: its (idempotency_key, user_id)
unique constraint is correct because the request_path column already embeds
the event_id, making each event's record distinct.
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
