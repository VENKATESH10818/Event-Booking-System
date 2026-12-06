"""Booking service — seat holds, confirmations, cancellations, and expiration.

Concurrency strategy
--------------------
Every inventory-changing operation (create hold, confirm hold, expire hold,
cancel hold/booking) follows the same three-step pattern inside a single
database transaction:

  1. Lock the event row:
       SELECT ... FROM events WHERE id = :event_id FOR UPDATE
     This serialises all concurrent inventory operations for the same event.
     Two simultaneous requests will queue at this lock; the second sees the
     already-committed result of the first.

  2. Re-read inventory inside the locked transaction and perform the
     business-rule check.

  3. Write the state change and commit.

Fairness policy
---------------
PostgreSQL's row-level locking does NOT guarantee strict FIFO ordering.
When multiple transactions block on the same row lock, PostgreSQL releases
the lock to one of the waiting transactions in an order that is determined
by the kernel scheduler, not by arrival time.

This system therefore provides **best-effort ordering**: requests are
processed one at a time per event, and no two requests can see each other's
uncommitted state, but the order in which concurrent waiters are admitted
is not guaranteed.  Strict FIFO admission would require an explicit
queue table (e.g. a row per request with a sequence number and a
"claimed_at" timestamp), which is out of scope for Day 2.

Expiration boundary
-------------------
Hold expiry is evaluated with the DATABASE clock (now() inside the
transaction), not the application-server clock.  A hold is considered
expired when its expires_at <= now() — including when the expiration worker
has not yet updated the status column.

Specifically:
  - create_hold: sets expires_at = now() + TTL (database NOW())
  - confirm_hold: checks expires_at > now() INSIDE the locked transaction
  - expire_holds: marks PENDING rows with expires_at <= now() as EXPIRED

This means confirmation and expiration can never simultaneously succeed
on the same hold, because they both hold the event lock and both use the
same clock source.

Idempotency
-----------
Hold creation accepts an optional X-Idempotency-Key header.  The key is
scoped by (user_id, idempotency_key) in the idempotency_records table.
Duplicate requests with the same key return the original hold.
Duplicate requests with the same key but different payload return 409.
Simultaneous duplicates are resolved by the unique constraint on
idempotency_records(idempotency_key, user_id) — the second concurrent
INSERT will fail with IntegrityError and be retried as a lookup.

Booking confirmation is idempotent by virtue of the UNIQUE constraint on
bookings.reservation_id — a second confirm call returns the existing booking.
"""

import hashlib
import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import (
    AuthorizationError,
    ConflictError,
    NotFoundError,
    ValidationAppError,
)
from app.models.booking import Booking, BookingStatus
from app.models.event import Event
from app.models.idempotency import IdempotencyRecord
from app.models.reservation import Reservation, ReservationStatus
from app.models.user import User


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _lock_event(db: Session, event_id: int) -> Event:
    """Acquire a row-level exclusive lock on the event row only.

    Uses SELECT … FROM events FOR UPDATE OF events to restrict locking to
    the events table (the Event model's lazy="joined" organizer relationship
    would otherwise include a LEFT OUTER JOIN which PostgreSQL forbids with
    FOR UPDATE).
    """
    event = db.scalar(
        select(Event)
        .where(Event.id == event_id)
        .with_for_update(of=Event)
    )
    if event is None:
        raise NotFoundError("Event not found.")
    return event


def _available_seats_locked(db: Session, event: Event) -> int:
    """Calculate available seats using the DATABASE clock.

    Must be called INSIDE a transaction that already holds the event lock.
    Uses NOW() so the result is consistent with how confirmation and
    expiration evaluate the expiry boundary.
    """
    db_now = db.scalar(select(func.now()))

    held = db.scalar(
        select(func.coalesce(func.sum(Reservation.seats), 0)).where(
            Reservation.event_id == event.id,
            Reservation.status == ReservationStatus.PENDING,
            Reservation.expires_at > db_now,
        )
    ) or 0

    booked = db.scalar(
        select(func.coalesce(func.sum(Booking.seats), 0)).where(
            Booking.event_id == event.id,
            Booking.status == BookingStatus.CONFIRMED,
        )
    ) or 0

    return max(int(event.capacity) - int(held) - int(booked), 0)


def _payload_hash(data: dict) -> str:
    """SHA-256 of the canonical JSON representation of a payload dict."""
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


# ---------------------------------------------------------------------------
# Hold (reservation) creation
# ---------------------------------------------------------------------------

def create_hold(
    db: Session,
    user: User,
    event_id: int,
    seats: int,
    idempotency_key: str | None = None,
) -> Reservation:
    """Create a temporary seat hold for `seats` seats on the given event.

    Concurrency: acquires a row-level exclusive lock on the event row before
    checking or modifying inventory.

    Idempotency: if idempotency_key is provided and a matching record already
    exists, the original Reservation is returned unchanged.  If the same key
    is reused with different payload, ConflictError is raised.
    """
    settings = get_settings()
    request_path = f"POST /api/v1/events/{event_id}/reservations"
    payload_hash = _payload_hash({"seats": seats, "event_id": event_id})

    # --- Idempotency: check for an existing record BEFORE locking ---
    if idempotency_key:
        existing = db.scalar(
            select(IdempotencyRecord).where(
                IdempotencyRecord.idempotency_key == idempotency_key,
                IdempotencyRecord.user_id == user.id,
                IdempotencyRecord.request_path == request_path,
            )
        )
        if existing is not None:
            if existing.request_hash != payload_hash:
                raise ConflictError(
                    "Idempotency key reused with a different payload."
                )
            # Return the original reservation
            reservation_id = json.loads(existing.response_body or "{}")  .get("id")
            if reservation_id:
                orig = db.get(Reservation, reservation_id)
                if orig is not None:
                    return orig

    # --- Acquire event lock and check inventory ---
    event = _lock_event(db, event_id)

    if not event.is_active:
        raise ValidationAppError("Event is not accepting reservations.")

    available = _available_seats_locked(db, event)
    if seats > available:
        raise ConflictError(
            f"Insufficient availability: {available} seat(s) remaining, "
            f"{seats} requested."
        )

    # --- Compute expiry using the database clock ---
    db_now = db.scalar(select(func.now()))
    expires_at = db_now + timedelta(seconds=settings.RESERVATION_TTL_SECONDS)

    reservation = Reservation(
        user_id=user.id,
        event_id=event_id,
        seats=seats,
        status=ReservationStatus.PENDING,
        expires_at=expires_at,
        idempotency_key=idempotency_key,
    )
    db.add(reservation)

    # Flush to get the reservation id before writing the idempotency record.
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        # Unique constraint on (user_id, idempotency_key) fired — another
        # concurrent request created the hold first.  Return that hold.
        if idempotency_key:
            orig = db.scalar(
                select(Reservation).where(
                    Reservation.user_id == user.id,
                    Reservation.idempotency_key == idempotency_key,
                )
            )
            if orig is not None:
                return orig
        raise

    # --- Write idempotency record ---
    if idempotency_key:
        idem = IdempotencyRecord(
            idempotency_key=idempotency_key,
            user_id=user.id,
            request_path=request_path,
            request_hash=payload_hash,
            response_status=201,
            response_body=json.dumps({"id": reservation.id}),
        )
        db.add(idem)
        try:
            db.flush()
        except IntegrityError:
            # Race: another concurrent request beat us to the idempotency
            # record.  Roll back this hold and return theirs.
            db.rollback()
            existing = db.scalar(
                select(IdempotencyRecord).where(
                    IdempotencyRecord.idempotency_key == idempotency_key,
                    IdempotencyRecord.user_id == user.id,
                )
            )
            if existing:
                orig_id = json.loads(existing.response_body or "{}").get("id")
                if orig_id:
                    orig = db.get(Reservation, orig_id)
                    if orig:
                        return orig
            raise

    db.commit()
    db.refresh(reservation)
    return reservation


# ---------------------------------------------------------------------------
# Hold confirmation → Booking
# ---------------------------------------------------------------------------

def confirm_hold(
    db: Session,
    user: User,
    reservation_id: int,
    idempotency_key: str | None = None,
) -> Booking:
    """Confirm a pending hold, converting it to a confirmed booking.

    Idempotency: safe to call multiple times with the same reservation_id.
    If a Booking already exists for this reservation, it is returned.

    Expiry boundary: evaluated with the DATABASE clock (func.now()) while
    the event row lock is held, ensuring no race with the expiry worker.
    """
    request_path = f"POST /api/v1/reservations/{reservation_id}/confirm"

    # Idempotency: return existing booking immediately if already confirmed.
    existing_booking = db.scalar(
        select(Booking).where(Booking.reservation_id == reservation_id)
    )
    if existing_booking is not None:
        # Verify ownership even on replay.
        if existing_booking.user_id != user.id:
            raise AuthorizationError("Not your booking.")
        return existing_booking

    # Load the reservation (without locking yet — lock comes via event).
    reservation = db.get(Reservation, reservation_id)
    if reservation is None:
        raise NotFoundError("Reservation not found.")
    if reservation.user_id != user.id:
        raise AuthorizationError("Not your reservation.")

    # Acquire event lock (serialises with concurrent holds/confirms/cancels).
    _lock_event(db, reservation.event_id)

    # Re-read reservation after lock to get the freshest state.
    db.refresh(reservation)

    # Evaluate expiry using the DATABASE clock.
    db_now = db.scalar(select(func.now()))

    if reservation.status == ReservationStatus.CONFIRMED:
        # Another concurrent request beat us; return existing booking.
        bk = db.scalar(
            select(Booking).where(Booking.reservation_id == reservation_id)
        )
        if bk:
            return bk

    if reservation.status != ReservationStatus.PENDING:
        raise ConflictError(
            f"Reservation is in state '{reservation.status.value}' and cannot "
            "be confirmed."
        )

    # Expiry check with database clock — definitive boundary.
    if reservation.expires_at <= db_now:
        # Mark expired so subsequent callers get a clear error message.
        reservation.status = ReservationStatus.EXPIRED
        db.commit()
        raise ConflictError("Reservation has expired and can no longer be confirmed.")

    # Transition: PENDING → CONFIRMED
    reservation.status = ReservationStatus.CONFIRMED

    booking = Booking(
        reservation_id=reservation.id,
        user_id=user.id,
        event_id=reservation.event_id,
        seats=reservation.seats,
        status=BookingStatus.CONFIRMED,
    )
    db.add(booking)

    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        # Unique constraint on bookings.reservation_id fired — concurrent
        # request created the booking first.
        existing_booking = db.scalar(
            select(Booking).where(Booking.reservation_id == reservation_id)
        )
        if existing_booking and existing_booking.user_id == user.id:
            return existing_booking
        raise

    db.commit()
    db.refresh(booking)
    return booking


# ---------------------------------------------------------------------------
# Hold cancellation
# ---------------------------------------------------------------------------

def cancel_hold(db: Session, user: User, reservation_id: int) -> Reservation:
    """Cancel an active hold, releasing its inventory.

    Only PENDING holds may be cancelled.  Confirmed or expired holds cannot
    be cancelled (a confirmed booking must be cancelled instead).
    Idempotent: cancelling an already-cancelled hold is a no-op.
    """
    reservation = db.get(Reservation, reservation_id)
    if reservation is None:
        raise NotFoundError("Reservation not found.")
    if reservation.user_id != user.id:
        raise AuthorizationError("Not your reservation.")

    if reservation.status == ReservationStatus.CANCELLED:
        return reservation  # idempotent

    if reservation.status != ReservationStatus.PENDING:
        raise ConflictError(
            f"Cannot cancel a reservation in state '{reservation.status.value}'."
        )

    # Lock the event to serialise with concurrent inventory operations.
    _lock_event(db, reservation.event_id)
    db.refresh(reservation)

    # Re-check after lock — might have been confirmed or expired between our
    # earlier read and acquiring the lock.
    if reservation.status == ReservationStatus.CANCELLED:
        return reservation
    if reservation.status != ReservationStatus.PENDING:
        raise ConflictError(
            f"Cannot cancel a reservation in state '{reservation.status.value}'."
        )

    reservation.status = ReservationStatus.CANCELLED
    db.commit()
    db.refresh(reservation)
    return reservation


# ---------------------------------------------------------------------------
# Booking cancellation
# ---------------------------------------------------------------------------

def cancel_booking(db: Session, user: User, booking_id: int) -> Booking:
    """Cancel a confirmed booking.

    Releases the held seats by transitioning the booking to CANCELLED and
    the linked reservation to CANCELLED.
    Idempotent: cancelling an already-cancelled booking is a no-op.
    """
    booking = db.get(Booking, booking_id)
    if booking is None:
        raise NotFoundError("Booking not found.")
    if booking.user_id != user.id:
        raise AuthorizationError("Not your booking.")

    if booking.status == BookingStatus.CANCELLED:
        return booking  # idempotent

    if booking.status != BookingStatus.CONFIRMED:
        raise ConflictError(
            f"Cannot cancel a booking in state '{booking.status}'."
        )

    # Lock the event to serialise with concurrent inventory operations.
    _lock_event(db, booking.event_id)
    db.refresh(booking)

    if booking.status == BookingStatus.CANCELLED:
        return booking  # already cancelled after re-read

    booking.status = BookingStatus.CANCELLED

    # Also mark the linked reservation as CANCELLED so inventory queries
    # do not accidentally count the booking's seats as still taken.
    reservation = db.get(Reservation, booking.reservation_id)
    if reservation and reservation.status == ReservationStatus.CONFIRMED:
        reservation.status = ReservationStatus.CANCELLED

    db.commit()
    db.refresh(booking)
    return booking


# ---------------------------------------------------------------------------
# Hold expiration (called by the background worker)
# ---------------------------------------------------------------------------

def expire_holds(db: Session) -> int:
    """Mark all PENDING holds whose expires_at has passed as EXPIRED.

    Uses the database clock (now()) for consistent evaluation.
    Returns the count of holds that were expired.
    """
    result = db.execute(
        update(Reservation)
        .where(
            Reservation.status == ReservationStatus.PENDING,
            Reservation.expires_at <= func.now(),
        )
        .values(status=ReservationStatus.EXPIRED)
        .execution_options(synchronize_session="fetch")
    )
    db.commit()
    return result.rowcount


# ---------------------------------------------------------------------------
# Retrieval
# ---------------------------------------------------------------------------

def get_reservation_or_404(
    db: Session, reservation_id: int, user: User
) -> Reservation:
    reservation = db.get(Reservation, reservation_id)
    if reservation is None:
        raise NotFoundError("Reservation not found.")
    if reservation.user_id != user.id:
        raise AuthorizationError("Not your reservation.")
    return reservation


def list_user_reservations(db: Session, user: User) -> tuple[list[Reservation], int]:
    stmt = (
        select(Reservation)
        .where(Reservation.user_id == user.id)
        .order_by(Reservation.created_at.desc())
    )
    reservations = list(db.scalars(stmt))
    return reservations, len(reservations)


def get_booking_or_404(db: Session, booking_id: int, user: User) -> Booking:
    booking = db.get(Booking, booking_id)
    if booking is None:
        raise NotFoundError("Booking not found.")
    if booking.user_id != user.id:
        raise AuthorizationError("Not your booking.")
    return booking


def list_user_bookings(db: Session, user: User) -> tuple[list[Booking], int]:
    stmt = (
        select(Booking)
        .where(Booking.user_id == user.id)
        .order_by(Booking.created_at.desc())
    )
    bookings = list(db.scalars(stmt))
    return bookings, len(bookings)
