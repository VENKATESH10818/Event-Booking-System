"""Booking service — seat holds, confirmations, cancellations, and expiration.

Concurrency strategy
--------------------
Every inventory-changing operation (create hold, confirm hold, expire hold,
cancel hold/booking) follows the same three-step pattern inside a single
database transaction:

  1. Lock the event row:
       SELECT ... FROM events WHERE id = :event_id FOR UPDATE OF events
     This serialises all concurrent inventory operations for the same event.
     Two simultaneous requests will queue at this lock; the second sees the
     already-committed result of the first.

  2. Re-read inventory inside the locked transaction and perform the
     business-rule check.

  3. Write the state change and commit.

Time source
-----------
clock_timestamp() is used (not now()) wherever a wall-clock expiry check is
performed inside a long-running or queued transaction.  now() returns the
snapshot time at transaction start, which can be significantly stale when
many requests are waiting on the event-row lock.  clock_timestamp() always
returns the current wall-clock time, giving accurate expiry decisions.

Specifically:
  - create_hold: expires_at = clock_timestamp() + TTL
  - confirm_hold: checks expires_at > clock_timestamp() AFTER acquiring lock
  - _available_seats_locked: filters expires_at > clock_timestamp()
  - expire_holds: marks PENDING rows with expires_at <= clock_timestamp()
  - _reserved_seats (event_service): uses SELECT clock_timestamp() subquery

Idempotency
-----------
Hold creation accepts an optional X-Idempotency-Key header. The key is
scoped by (user_id, idempotency_key), across all events. Duplicate requests
with the same key and payload return the original hold; reuse with any
different payload, including a different event, returns 409.
Simultaneous duplicates are resolved by the unique constraint on
idempotency_records(idempotency_key, user_id).

The idempotency pre-check and the hold-creation both happen INSIDE the
event-row lock.  This prevents a window where two concurrent requests both
find no existing record, both succeed through the pre-check, and then race
to create a reservation.

Fairness policy
---------------
Best-effort ordering via PostgreSQL row locking.  Strict FIFO is not
guaranteed.  See docs/concurrency-and-booking.md for details.
"""

import hashlib
import json
import logging
from datetime import timedelta

from sqlalchemy import func, select, update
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

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _clock_now(db: Session):
    """Return the current wall-clock time from the database.

    Uses clock_timestamp() rather than now() because now() returns the
    transaction snapshot time, which is stale when a transaction has been
    blocked on a row lock for any significant period.
    """
    return db.scalar(select(func.clock_timestamp()))


def _lock_event(db: Session, event_id: int) -> Event:
    """Acquire a row-level exclusive lock on the event row only.

    Uses FOR UPDATE OF events to restrict the lock to the events table.
    The Event model uses lazy='joined' for the organizer relationship which
    produces a LEFT OUTER JOIN; PostgreSQL rejects FOR UPDATE on the
    nullable side of an outer join, so OF events is required.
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
    """Calculate available seats using the DATABASE wall-clock time.

    Must be called INSIDE a transaction that already holds the event lock.
    Uses clock_timestamp() for accurate expiry evaluation even if the
    transaction has been queued behind another transaction for some time.
    """
    db_now = _clock_now(db)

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


def _reservation_response(reservation: Reservation) -> dict:
    return {
        "id": reservation.id,
        "event_id": reservation.event_id,
        "seats": reservation.seats,
        "status": reservation.status.value,
        "expires_at": reservation.expires_at.isoformat(),
        "created_at": reservation.created_at.isoformat(),
    }


def _booking_response(booking: Booking) -> dict:
    return {
        "id": booking.id,
        "reservation_id": booking.reservation_id,
        "event_id": booking.event_id,
        "seats": booking.seats,
        "status": booking.status,
        "booked_at": booking.booked_at.isoformat(),
        "created_at": booking.created_at.isoformat(),
    }


def _replay_idempotency_record(
    db: Session,
    record: IdempotencyRecord,
    request_hash: str,
    result_model,
    response_fields: set[str],
):
    if record.request_hash != request_hash:
        raise ConflictError("Idempotency key reused with a different payload.")

    response = json.loads(record.response_body or "{}")
    if response_fields.issubset(response):
        return response

    result_id = response.get("id")
    result = db.get(result_model, result_id) if result_id else None
    if result is None:
        raise ConflictError("The original idempotency result is no longer available.")
    return result


def _store_idempotency_record(
    db: Session,
    user: User,
    key: str,
    request_path: str,
    request_hash: str,
    response_status: int,
    response_body: dict,
    result_model,
    response_fields: set[str],
):
    db.add(
        IdempotencyRecord(
            idempotency_key=key,
            user_id=user.id,
            request_path=request_path,
            request_hash=request_hash,
            response_status=response_status,
            response_body=json.dumps(response_body),
        )
    )
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(IdempotencyRecord).where(
                IdempotencyRecord.idempotency_key == key,
                IdempotencyRecord.user_id == user.id,
            )
        )
        if existing is None:
            raise
        return _replay_idempotency_record(
            db, existing, request_hash, result_model, response_fields
        )
    return None


# ---------------------------------------------------------------------------
# Hold (reservation) creation
# ---------------------------------------------------------------------------

def create_hold(
    db: Session,
    user: User,
    event_id: int,
    seats: int,
    idempotency_key: str | None = None,
) -> Reservation | dict[str, int | str]:
    """Create a temporary seat hold for `seats` seats on the given event.

    Idempotency pre-check and inventory check both happen AFTER acquiring
    the event-row lock so there is no race window between them.

    Idempotency: if idempotency_key is provided and a matching record already
    exists for this user, the original Reservation is returned unchanged. If
    the key is reused with a different payload (including a different event),
    409 is returned.
    """
    settings = get_settings()
    request_path = f"POST /api/v1/events/{event_id}/reservations"
    payload_hash = _payload_hash({"seats": seats, "event_id": event_id})

    # --- Acquire event lock FIRST — idempotency check happens under lock ---
    event = _lock_event(db, event_id)

    # --- Idempotency: keys are user-global, not event-path scoped ---
    if idempotency_key:
        existing = db.scalar(
            select(IdempotencyRecord).where(
                IdempotencyRecord.idempotency_key == idempotency_key,
                IdempotencyRecord.user_id == user.id,
            )
        )
        if existing is not None:
            return _replay_idempotency_record(
                db,
                existing,
                payload_hash,
                Reservation,
                {"id", "event_id", "seats", "status", "expires_at", "created_at"},
            )

    if not event.is_active:
        raise ValidationAppError("Event is not accepting reservations.")

    # --- Check inventory (still under event lock) ---
    available = _available_seats_locked(db, event)
    if seats > available:
        raise ConflictError(
            f"Insufficient availability: {available} seat(s) remaining, "
            f"{seats} requested."
        )

    # --- Compute expiry using wall-clock database time ---
    expires_at = _clock_now(db) + timedelta(seconds=settings.RESERVATION_TTL_SECONDS)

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
        # A concurrent request already created this user's hold with this
        # key. Return it only when its payload is identical.
        if idempotency_key:
            orig = db.scalar(
                select(Reservation).where(
                    Reservation.user_id == user.id,
                    Reservation.event_id == event_id,
                    Reservation.idempotency_key == idempotency_key,
                )
            )
            if orig is not None:
                if orig.seats != seats:
                    raise ConflictError(
                        "Idempotency key reused with a different payload."
                    )
                return orig
        raise

    db.refresh(reservation)

    # --- Write the original response with the reservation in one transaction ---
    if idempotency_key:
        replay = _store_idempotency_record(
            db,
            user,
            idempotency_key,
            request_path,
            payload_hash,
            201,
            _reservation_response(reservation),
            Reservation,
            {"id", "event_id", "seats", "status", "expires_at", "created_at"},
        )
        if replay is not None:
            return replay

    db.commit()
    db.refresh(reservation)
    logger.info(
        "Hold created reservation_id=%s event_id=%s user_id=%s seats=%s",
        reservation.id,
        reservation.event_id,
        user.id,
        reservation.seats,
    )
    return reservation


# ---------------------------------------------------------------------------
# Hold confirmation → Booking
# ---------------------------------------------------------------------------

def confirm_hold(
    db: Session,
    user: User,
    reservation_id: int,
    event_id: int | None = None,
    idempotency_key: str | None = None,
) -> Booking | dict[str, int | str]:
    """Confirm a pending hold, converting it to a confirmed booking.

    Idempotent: if a Booking already exists for this reservation it is
    returned (after ownership check).

    State transitions allowed:
      PENDING  → CONFIRMED  (creates Booking)
      CONFIRMED → returns existing Booking (idempotent)
    All other states (CANCELLED, EXPIRED) → 409 Conflict.

    Expiry boundary: evaluated with clock_timestamp() AFTER acquiring the
    event-row lock, ensuring no race with the expiry worker.

    event_id parameter: when supplied (from the URL), validates that the
    reservation belongs to that event before proceeding.
    """

    # Load reservation before acquiring lock (needs event_id for the lock).
    reservation = db.get(Reservation, reservation_id)
    if reservation is None:
        raise NotFoundError("Reservation not found.")
    if reservation.user_id != user.id:
        raise AuthorizationError("Not your reservation.")

    # Event ID mismatch check (when caller supplies the event_id from URL).
    if event_id is not None and reservation.event_id != event_id:
        raise ValidationAppError(
            f"Reservation {reservation_id} does not belong to event {event_id}."
        )

    # Acquire event lock BEFORE re-reading the reservation or checking expiry.
    _lock_event(db, reservation.event_id)

    # Re-read the reservation after acquiring the lock (freshest committed state).
    db.refresh(reservation)

    request_path = f"POST /api/v1/reservations/{reservation_id}/confirm"
    payload_hash = _payload_hash(
        {"operation": "confirm_hold", "reservation_id": reservation_id}
    )
    response_fields = {
        "id", "reservation_id", "event_id", "seats", "status", "booked_at", "created_at"
    }

    if idempotency_key:
        existing_record = db.scalar(
            select(IdempotencyRecord).where(
                IdempotencyRecord.idempotency_key == idempotency_key,
                IdempotencyRecord.user_id == user.id,
            )
        )
        if existing_record is not None:
            return _replay_idempotency_record(
                db, existing_record, payload_hash, Booking, response_fields
            )

    # Idempotency: return existing booking if already confirmed.
    if reservation.status == ReservationStatus.CONFIRMED:
        existing_booking = db.scalar(
            select(Booking).where(Booking.reservation_id == reservation_id)
        )
        if existing_booking is not None:
            if existing_booking.user_id != user.id:
                raise AuthorizationError("Not your booking.")
            if idempotency_key:
                db.refresh(existing_booking)
                replay = _store_idempotency_record(
                    db,
                    user,
                    idempotency_key,
                    request_path,
                    payload_hash,
                    201,
                    _booking_response(existing_booking),
                    Booking,
                    response_fields,
                )
                if replay is not None:
                    return replay
                db.commit()
            return existing_booking

    # Reject non-pending states.
    if reservation.status != ReservationStatus.PENDING:
        raise ConflictError(
            f"Reservation is in state '{reservation.status.value}' and cannot "
            "be confirmed."
        )

    # Expiry check with wall-clock database time — definitive boundary.
    db_now = _clock_now(db)
    if reservation.expires_at <= db_now:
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
        # Unique constraint on bookings.reservation_id fired — another
        # concurrent request created the booking first.
        existing_booking = db.scalar(
            select(Booking).where(Booking.reservation_id == reservation_id)
        )
        if existing_booking and existing_booking.user_id == user.id:
            return existing_booking
        raise

    db.refresh(booking)
    if idempotency_key:
        replay = _store_idempotency_record(
            db,
            user,
            idempotency_key,
            request_path,
            payload_hash,
            201,
            _booking_response(booking),
            Booking,
            response_fields,
        )
        if replay is not None:
            return replay

    db.commit()
    db.refresh(booking)
    logger.info(
        "Booking confirmed booking_id=%s reservation_id=%s event_id=%s user_id=%s seats=%s",
        booking.id,
        booking.reservation_id,
        booking.event_id,
        user.id,
        booking.seats,
    )
    return booking


# ---------------------------------------------------------------------------
# Hold cancellation
# ---------------------------------------------------------------------------

def cancel_hold(
    db: Session,
    user: User,
    reservation_id: int,
    event_id: int | None = None,
) -> Reservation:
    """Cancel an active hold, releasing its inventory.

    Only PENDING holds may be cancelled.  CANCELLED is idempotent.
    CONFIRMED, EXPIRED → 409.

    event_id: when supplied, validates the reservation belongs to that event.
    """
    reservation = db.get(Reservation, reservation_id)
    if reservation is None:
        raise NotFoundError("Reservation not found.")
    if reservation.user_id != user.id:
        raise AuthorizationError("Not your reservation.")

    if event_id is not None and reservation.event_id != event_id:
        raise ValidationAppError(
            f"Reservation {reservation_id} does not belong to event {event_id}."
        )

    if reservation.status == ReservationStatus.CANCELLED:
        return reservation  # idempotent

    if reservation.status != ReservationStatus.PENDING:
        raise ConflictError(
            f"Cannot cancel a reservation in state '{reservation.status.value}'."
        )

    # Lock the event to serialise with concurrent inventory operations.
    _lock_event(db, reservation.event_id)
    db.refresh(reservation)

    # Re-check after lock — might have been confirmed or expired between the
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
    logger.info(
        "Hold cancelled reservation_id=%s event_id=%s user_id=%s",
        reservation.id,
        reservation.event_id,
        user.id,
    )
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
    logger.info(
        "Booking cancelled booking_id=%s event_id=%s user_id=%s seats=%s",
        booking.id,
        booking.event_id,
        user.id,
        booking.seats,
    )
    return booking


# ---------------------------------------------------------------------------
# Hold expiration (called by the background worker)
# ---------------------------------------------------------------------------

def expire_holds(db: Session) -> int:
    """Mark all PENDING holds whose expires_at has passed as EXPIRED.

    Locks each affected event before updating reservations, using the same
    event-row lock as confirmation and other inventory transitions.
    Returns the count of holds that were expired.
    """
    event_ids = db.scalars(
        select(Reservation.event_id)
        .where(
            Reservation.status == ReservationStatus.PENDING,
            Reservation.expires_at <= func.clock_timestamp(),
        )
        .distinct()
        .order_by(Reservation.event_id)
    ).all()

    expired_count = 0
    for event_id in event_ids:
        _lock_event(db, event_id)
        result = db.execute(
            update(Reservation)
            .where(
                Reservation.event_id == event_id,
                Reservation.status == ReservationStatus.PENDING,
                Reservation.expires_at <= func.clock_timestamp(),
            )
            .values(status=ReservationStatus.EXPIRED)
            .execution_options(synchronize_session="fetch")
        )
        expired_count += result.rowcount or 0

    db.commit()
    return expired_count


# ---------------------------------------------------------------------------
# Retrieval
# ---------------------------------------------------------------------------

def get_reservation_or_404(
    db: Session,
    reservation_id: int,
    user: User,
    event_id: int | None = None,
) -> Reservation:
    reservation = db.get(Reservation, reservation_id)
    if reservation is None:
        raise NotFoundError("Reservation not found.")
    if reservation.user_id != user.id:
        raise AuthorizationError("Not your reservation.")
    if event_id is not None and reservation.event_id != event_id:
        raise ValidationAppError(
            f"Reservation {reservation_id} does not belong to event {event_id}."
        )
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
