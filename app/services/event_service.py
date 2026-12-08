import logging

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.exceptions import AuthorizationError, NotFoundError, ValidationAppError
from app.models.booking import Booking, BookingStatus
from app.models.event import Event
from app.models.reservation import Reservation, ReservationStatus
from app.models.user import User
from app.schemas.event import EventCreate, EventUpdate

logger = logging.getLogger(__name__)


def create_event(db: Session, organizer: User, data: EventCreate) -> Event:
    event = Event(
        organizer_id=organizer.id,
        title=data.title,
        description=data.description,
        venue=data.venue,
        starts_at=data.starts_at,
        ends_at=data.ends_at,
        capacity=data.capacity,
        is_active=data.is_active,
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    logger.info("Event created event_id=%s organizer_id=%s capacity=%s", event.id, organizer.id, event.capacity)
    return event


def update_event(db: Session, organizer: User, event: Event, data: EventUpdate) -> Event:
    if event.organizer_id != organizer.id:
        raise AuthorizationError("Only the event organizer can modify this event.")

    # Acquire the event-row lock first so this capacity check is serialised
    # with concurrent create_hold / confirm_hold / cancel operations.
    # Re-load the event inside the lock so we see the latest committed state.
    locked_event = db.scalar(
        select(Event)
        .where(Event.id == event.id)
        .with_for_update(of=Event)
    )

    if data.capacity is not None:
        # Re-read inventory inside the transaction (after acquiring lock).
        booked = _booked_seats(db, locked_event.id)
        held = _reserved_seats_db(db, locked_event.id)
        required = booked + held
        if data.capacity < required:
            db.rollback()
            raise ValidationAppError(
                f"Capacity cannot be reduced below the {required} seats already "
                f"booked ({booked}) or held by active reservations ({held})."
            )

    # Apply only explicitly provided fields, then validate merged dates.
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(locked_event, field, value)

    if (
        locked_event.starts_at is not None
        and locked_event.ends_at is not None
        and locked_event.ends_at <= locked_event.starts_at
    ):
        db.rollback()
        raise ValidationAppError("ends_at must be later than starts_at.")

    db.commit()
    db.refresh(locked_event)
    logger.info("Event updated event_id=%s organizer_id=%s capacity=%s", locked_event.id, organizer.id, locked_event.capacity)
    return locked_event


def _reserved_seats_db(db: Session, event_id: int) -> int:
    """Active pending seats — uses the DATABASE wall-clock (clock_timestamp()).

    This is authoritative: it matches the same time source used by the
    booking service so capacity checks in update_event are consistent with
    inventory checks in create_hold / confirm_hold.
    """
    result = db.execute(
        select(func.coalesce(func.sum(Reservation.seats), 0)).where(
            Reservation.event_id == event_id,
            Reservation.status == ReservationStatus.PENDING,
            Reservation.expires_at > func.clock_timestamp(),
        )
    )
    return int(result.scalar_one())


def _reserved_seats(db: Session, event_id: int) -> int:
    """Public alias kept for callers outside the locked update path."""
    return _reserved_seats_db(db, event_id)


def _booked_seats(db: Session, event_id: int) -> int:
    """Seats locked in by confirmed bookings."""
    result = db.execute(
        select(func.coalesce(func.sum(Booking.seats), 0)).where(
            Booking.event_id == event_id,
            Booking.status == BookingStatus.CONFIRMED,
        )
    )
    return int(result.scalar_one())


def availability(db: Session, event: Event) -> dict:
    # Keep both inventory aggregates under one PostgreSQL statement snapshot.
    # Under READ COMMITTED, two separate SELECTs could straddle a confirmation
    # commit and count the same seats as both a hold and a booking.
    row = db.execute(
        select(
            Event.capacity,
            select(func.coalesce(func.sum(Reservation.seats), 0))
            .where(
                Reservation.event_id == Event.id,
                Reservation.status == ReservationStatus.PENDING,
                Reservation.expires_at > func.clock_timestamp(),
            )
            .correlate(Event)
            .scalar_subquery()
            .label("reserved_seats"),
            select(func.coalesce(func.sum(Booking.seats), 0))
            .where(
                Booking.event_id == Event.id,
                Booking.status == BookingStatus.CONFIRMED,
            )
            .correlate(Event)
            .scalar_subquery()
            .label("booked_seats"),
        ).where(Event.id == event.id)
    ).one_or_none()
    if row is None:
        raise NotFoundError("Event not found.")

    capacity = int(row.capacity)
    reserved = int(row.reserved_seats or 0)
    booked = int(row.booked_seats or 0)
    available = max(capacity - reserved - booked, 0)
    return {
        "event_id": event.id,
        "capacity": capacity,
        "reserved_seats": reserved,
        "booked_seats": booked,
        "available_seats": available,
        "is_sold_out": available == 0,
    }


def list_events(db: Session, active_only: bool = True) -> tuple[list[Event], int]:
    """List events. The total uses the SAME filter as the listing, so
    `total` always equals the number of items the filter matches (no
    pagination yet, so total == len(items))."""
    condition = Event.is_active.is_(True) if active_only else None
    stmt = select(Event)
    count_stmt = select(func.count()).select_from(Event)
    if condition is not None:
        stmt = stmt.where(condition)
        count_stmt = count_stmt.where(condition)
    stmt = stmt.order_by(Event.starts_at.nulls_last(), Event.id.desc())
    events = list(db.scalars(stmt))
    total = int(db.scalar(count_stmt) or 0)
    return events, total


def get_event_or_404(db: Session, event_id: int) -> Event:
    event = db.get(Event, event_id)
    if not event:
        raise NotFoundError("Event not found.")
    return event


def get_event_availability(db: Session, event_id: int) -> dict:
    event = get_event_or_404(db, event_id)
    return availability(db, event)
