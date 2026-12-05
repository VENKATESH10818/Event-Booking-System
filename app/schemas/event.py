from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class EventCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    venue: str | None = Field(default=None, max_length=200)
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    capacity: int = Field(gt=0, le=1_000_000, description="Fixed total number of seats")
    is_active: bool = True


class EventUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    venue: str | None = Field(default=None, max_length=200)
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    capacity: int | None = Field(default=None, gt=0, le=1_000_000)
    is_active: bool | None = None


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    organizer_id: int
    title: str
    description: str | None
    venue: str | None
    starts_at: datetime | None
    ends_at: datetime | None
    capacity: int
    is_active: bool
    created_at: datetime
    updated_at: datetime


class EventAvailabilityOut(BaseModel):
    event_id: int
    capacity: int
    reserved_seats: int
    booked_seats: int
    available_seats: int
    is_sold_out: bool


class EventListOut(BaseModel):
    items: list[EventOut]
    total: int
