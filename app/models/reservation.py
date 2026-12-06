import enum
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin


class ReservationStatus(str, enum.Enum):
    PENDING = "pending"        # hold is active until expires_at
    CONFIRMED = "confirmed"    # converted into a booking
    CANCELLED = "cancelled"    # released by the user/system
    EXPIRED = "expired"        # hold timed out without confirmation


class Reservation(Base, TimestampMixin):
    """A temporary hold on seats, released automatically when expires_at passes."""

    __tablename__ = "reservations"
    __table_args__ = (
        CheckConstraint("seats > 0", name="seats_positive"),
        # Idempotency key is scoped per (user, event): the same key may be
        # reused across different events independently.  Within the same event
        # the key guarantees exactly-once hold creation.
        UniqueConstraint(
            "user_id", "event_id", "idempotency_key",
            name="uq_reservations_user_event_idempotency_key",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_id: Mapped[int] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"), nullable=False, index=True
    )
    seats: Mapped[int] = mapped_column(nullable=False)
    status: Mapped[ReservationStatus] = mapped_column(
        Enum(
            ReservationStatus,
            name="reservation_status",
            native_enum=True,
            values_callable=lambda x: [e.value for e in x],
        ),
        nullable=False,
        default=ReservationStatus.PENDING,
        server_default="pending",
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(100), nullable=True)

    user: Mapped["User"] = relationship(back_populates="reservations")
    event: Mapped["Event"] = relationship(back_populates="reservations")
    booking: Mapped["Booking | None"] = relationship(back_populates="reservation", uselist=False)


Index("ix_reservations_event_pending", Reservation.event_id, Reservation.status)
