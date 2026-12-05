from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import AuthorizationError, NotFoundError, ValidationAppError
from app.models.booking import Booking, BookingStatus
from app.models.event import Event
from app.models.reservation import Reservation, ReservationStatus
from app.models.user import User
from app.schemas.event import EventCreate, EventUpdate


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
    return event


def update_event(db: Session, organizer: User, event: Event, data: EventUpdate) -> Event:
    if event.organizer_id != organizer.id:
        raise AuthorizationError("Only the event organizer can modify this event.")

    booked = _booked_seats(db, event.id)
    if data.capacity is not None and data.capacity < booked:
        raise ValidationAppError(
            f"Capacity cannot be reduced below the {booked} already-confirmed seats."
        )

    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(event, field, value)

    db.commit()
    db.refresh(event)
    return event


def _reserved_seats(db: Session, event_id: int) -> int:
    """Seats currently held by non-expired pending reservations."""
    now = datetime.now(timezone.utc)
    result = db.execute(
        select(func.coalesce(func.sum(Reservation.seats), 0)).where(
            Reservation.event_id == event_id,
            Reservation.status == ReservationStatus.PENDING,
            Reservation.expires_at > now,
        )
    )
    return int(result.scalar_one())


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
    reserved = _reserved_seats(db, event.id)
    booked = _booked_seats(db, event.id)
    available = max(event.capacity - reserved - booked, 0)
    return {
        "event_id": event.id,
        "capacity": event.capacity,
        "reserved_seats": reserved,
        "booked_seats": booked,
        "available_seats": available,
        "is_sold_out": available == 0,
    }


def list_events(db: Session, active_only: bool = True) -> tuple[list[Event], int]:
    stmt = select(Event)
    if active_only:
        stmt = stmt.where(Event.is_active.is_(True))
    stmt = stmt.order_by(Event.starts_at.nulls_last(), Event.id.desc())
    events = list(db.scalars(stmt))
    total = db.scalar(select(func.count()).select_from(Event))
    return events, int(total or 0)


def get_event_or_404(db: Session, event_id: int) -> Event:
    event = db.get(Event, event_id)
    if not event:
        raise NotFoundError("Event not found.")
    return event


def get_event_availability(db: Session, event_id: int) -> dict:
    event = get_event_or_404(db, event_id)
    return availability(db, event)
