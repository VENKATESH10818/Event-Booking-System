"""Booking API: seat holds (reservations) and confirmed bookings.

Authorization
-------------
All booking endpoints require an authenticated CUSTOMER account.
Organizers use the events API; they cannot create or manage bookings.

event_id URL validation
-----------------------
Endpoints nested under /events/{event_id}/ validate that the referenced
reservation or booking actually belongs to that event, returning 422 if
the IDs do not match.

Endpoints
---------
POST   /events/{event_id}/reservations       — create a seat hold
GET    /events/{event_id}/reservations/{id}  — get a reservation (owner only)
DELETE /events/{event_id}/reservations/{id}  — cancel a hold (owner only)
POST   /reservations/{id}/confirm            — confirm a hold → booking
GET    /me/reservations                      — list caller's holds
GET    /me/bookings                          — list caller's bookings
GET    /bookings/{id}                        — get a booking (owner only)
DELETE /bookings/{id}                        — cancel a booking (owner only)
"""
from fastapi import APIRouter, Depends, Header, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_customer
from app.db.session import get_db
from app.models.user import User
from app.schemas.booking import (
    BookingListOut,
    BookingOut,
    HoldRequest,
    ReservationListOut,
    ReservationOut,
)
from app.services import booking_service

router = APIRouter(tags=["bookings"])


# ---------------------------------------------------------------------------
# Holds / Reservations
# ---------------------------------------------------------------------------

@router.post(
    "/events/{event_id}/reservations",
    response_model=ReservationOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a seat hold (customers only)",
)
def create_reservation(
    event_id: int,
    data: HoldRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_customer),
    x_idempotency_key: str | None = Header(default=None, alias="X-Idempotency-Key"),
):
    """Hold seats on an event.  Supply **X-Idempotency-Key** to make retries safe."""
    return booking_service.create_hold(
        db, current_user, event_id, data.seats, idempotency_key=x_idempotency_key
    )


@router.get(
    "/events/{event_id}/reservations/{reservation_id}",
    response_model=ReservationOut,
    summary="Get a reservation (customers only)",
)
def get_reservation(
    event_id: int,
    reservation_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_customer),
):
    """Returns 422 if the reservation does not belong to the given event."""
    return booking_service.get_reservation_or_404(
        db, reservation_id, current_user, event_id=event_id
    )


@router.delete(
    "/events/{event_id}/reservations/{reservation_id}",
    response_model=ReservationOut,
    summary="Cancel a seat hold (customers only)",
)
def cancel_reservation(
    event_id: int,
    reservation_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_customer),
):
    """Cancel an active hold, returning its seats to the available pool.
    Returns 422 if the reservation does not belong to the given event.
    """
    return booking_service.cancel_hold(
        db, current_user, reservation_id, event_id=event_id
    )


@router.post(
    "/reservations/{reservation_id}/confirm",
    response_model=BookingOut,
    status_code=status.HTTP_201_CREATED,
    summary="Confirm a hold into a booking (customers only)",
)
def confirm_reservation(
    reservation_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_customer),
    x_idempotency_key: str | None = Header(default=None, alias="X-Idempotency-Key"),
):
    """Convert a pending hold into a confirmed booking.

    Safe to call multiple times with the same reservation — returns the
    existing booking on replay.
    """
    return booking_service.confirm_hold(
        db,
        current_user,
        reservation_id,
        idempotency_key=x_idempotency_key,
    )


# ---------------------------------------------------------------------------
# "My" endpoints — derived from JWT identity
# ---------------------------------------------------------------------------

@router.get(
    "/me/reservations",
    response_model=ReservationListOut,
    summary="List my reservations (customers only)",
)
def list_my_reservations(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_customer),
):
    items, total = booking_service.list_user_reservations(db, current_user)
    return {"items": items, "total": total}


@router.get(
    "/me/bookings",
    response_model=BookingListOut,
    summary="List my bookings (customers only)",
)
def list_my_bookings(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_customer),
):
    items, total = booking_service.list_user_bookings(db, current_user)
    return {"items": items, "total": total}


# ---------------------------------------------------------------------------
# Booking management
# ---------------------------------------------------------------------------

@router.get(
    "/bookings/{booking_id}",
    response_model=BookingOut,
    summary="Get a booking (customers only)",
)
def get_booking(
    booking_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_customer),
):
    return booking_service.get_booking_or_404(db, booking_id, current_user)


@router.delete(
    "/bookings/{booking_id}",
    response_model=BookingOut,
    summary="Cancel a booking (customers only)",
)
def cancel_booking(
    booking_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_customer),
):
    """Cancel a confirmed booking, releasing its seats."""
    return booking_service.cancel_booking(db, current_user, booking_id)
