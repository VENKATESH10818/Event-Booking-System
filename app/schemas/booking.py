"""Pydantic schemas for reservations (holds) and confirmed bookings."""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


# ---------------------------------------------------------------------------
# Hold / Reservation
# ---------------------------------------------------------------------------

class HoldRequest(BaseModel):
    """Customer requests a seat hold on an event."""

    seats: int = Field(gt=0, le=500, description="Number of seats to hold (1-500)")


class ReservationOut(BaseModel):
    """Public representation of a seat hold."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    event_id: int
    seats: int
    status: str
    expires_at: datetime
    created_at: datetime


# ---------------------------------------------------------------------------
# Booking confirmation
# ---------------------------------------------------------------------------

class ConfirmHoldRequest(BaseModel):
    """Body for confirming a pending hold into a booking.

    No required fields — the reservation_id comes from the URL path.
    An optional idempotency_key can be supplied to make retries safe.
    """
    pass


class BookingOut(BaseModel):
    """Public representation of a confirmed booking."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    reservation_id: int
    event_id: int
    seats: int
    status: str
    booked_at: datetime
    created_at: datetime


class BookingListOut(BaseModel):
    items: list[BookingOut]
    total: int


class ReservationListOut(BaseModel):
    items: list[ReservationOut]
    total: int
