from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_organizer
from app.db.session import get_db
from app.models.user import User
from app.schemas.event import (
    EventAvailabilityOut,
    EventCreate,
    EventListOut,
    EventOut,
    EventUpdate,
)
from app.services import event_service

router = APIRouter(prefix="/events", tags=["events"])


@router.post(
    "",
    response_model=EventOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create an event (organizer only)",
)
def create_event(
    data: EventCreate,
    organizer: User = Depends(require_organizer),
    db: Session = Depends(get_db),
) -> object:
    return event_service.create_event(db, organizer, data)


@router.get(
    "",
    response_model=EventListOut,
    summary="List events",
)
def list_events(
    active_only: bool = Query(default=True, description="Only include active events"),
    db: Session = Depends(get_db),
) -> dict:
    events, total = event_service.list_events(db, active_only=active_only)
    return {"items": events, "total": total}


@router.get(
    "/{event_id}",
    response_model=EventOut,
    summary="Get event details",
)
def get_event(event_id: int, db: Session = Depends(get_db)) -> object:
    return event_service.get_event_or_404(db, event_id)


@router.get(
    "/{event_id}/availability",
    response_model=EventAvailabilityOut,
    summary="Get event availability",
)
def get_availability(
    event_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> dict:
    """Seat availability computed from pending reservations and confirmed bookings."""
    return event_service.get_event_availability(db, event_id)


@router.patch(
    "/{event_id}",
    response_model=EventOut,
    summary="Update an event (own events, organizer only)",
)
def update_event(
    event_id: int,
    data: EventUpdate,
    organizer: User = Depends(require_organizer),
    db: Session = Depends(get_db),
) -> object:
    event = event_service.get_event_or_404(db, event_id)
    return event_service.update_event(db, organizer, event, data)
