from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin


class BookingStatus:
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"


class Booking(Base, TimestampMixin):
    """A confirmed, paid-for seat allocation derived from a reservation."""

    __tablename__ = "bookings"
    __table_args__ = (UniqueConstraint("reservation_id", name="uq_bookings_reservation"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    reservation_id: Mapped[int] = mapped_column(
        ForeignKey("reservations.id", ondelete="RESTRICT"), nullable=False
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_id: Mapped[int] = mapped_column(
        ForeignKey("events.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    seats: Mapped[int] = mapped_column(nullable=False)
    status: Mapped[str] = mapped_column(
        default=BookingStatus.CONFIRMED, server_default=text("'confirmed'"), nullable=False
    )
    booked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )

    reservation: Mapped["Reservation"] = relationship(back_populates="booking")
    event: Mapped["Event"] = relationship(back_populates="bookings")
    user: Mapped["User"] = relationship()
