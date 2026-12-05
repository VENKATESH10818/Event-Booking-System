import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import insert

from app.models.reservation import Reservation, ReservationStatus

API = "/api/v1"


def _unique_email():
    return f"user-{uuid.uuid4().hex[:10]}@example.com"


def _register_user(client):
    email = _unique_email()
    res = client.post(
        f"{API}/auth/register",
        json={"email": email, "password": "SuperSecret1!", "full_name": "Test User"},
    )
    assert res.status_code == 201
    return email


def _headers(client, role="organizer", make_organizer=None):
    """Register a user, provision the role the trusted way, return auth headers."""
    email = _register_user(client)
    if role == "organizer":
        assert make_organizer is not None, "organizers must be provisioned via the trusted path"
        make_organizer(email)
    res = client.post(
        f"{API}/auth/login", json={"email": email, "password": "SuperSecret1!"}
    )
    assert res.status_code == 200
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def _event_payload(**overrides):
    payload = {
        "title": "Annual Tech Conference",
        "description": "A day of talks and workshops.",
        "venue": "Grand Hall",
        "capacity": 100,
    }
    payload.update(overrides)
    return payload


def _insert_pending_reservation(db_session, event_id, user_id, seats):
    """Insert an active seat hold directly, as the booking flow will do."""
    reservation_id = db_session.execute(
        insert(Reservation)
        .values(
            user_id=user_id,
            event_id=event_id,
            seats=seats,
            status=ReservationStatus.PENDING,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
        )
        .returning(Reservation.id)
    ).scalar_one()
    db_session.commit()
    return reservation_id


class TestEventCreation:
    def test_organizer_creates_event(self, client, make_organizer, db_session):
        from app.models.event import Event

        res = client.post(
            f"{API}/events",
            json=_event_payload(capacity=50),
            headers=_headers(client, make_organizer=make_organizer),
        )
        assert res.status_code == 201
        body = res.json()
        assert body["title"] == "Annual Tech Conference"
        assert body["capacity"] == 50
        assert body["is_active"] is True
        # The event really is in the database with an organizer owner.
        event = db_session.get(Event, body["id"])
        assert event is not None
        assert event.capacity == 50

    def test_customer_cannot_create_event(self, client, make_organizer):
        res = client.post(
            f"{API}/events",
            json=_event_payload(),
            headers=_headers(client, role="customer", make_organizer=make_organizer),
        )
        assert res.status_code == 403
        assert res.json()["error"]["code"] == "forbidden"

    def test_anonymous_cannot_create_event(self, client):
        res = client.post(f"{API}/events", json=_event_payload())
        assert res.status_code == 401

    def test_zero_capacity_rejected(self, client, make_organizer):
        res = client.post(
            f"{API}/events",
            json=_event_payload(capacity=0),
            headers=_headers(client, make_organizer=make_organizer),
        )
        assert res.status_code == 422

    def test_negative_capacity_rejected(self, client, make_organizer):
        res = client.post(
            f"{API}/events",
            json=_event_payload(capacity=-5),
            headers=_headers(client, make_organizer=make_organizer),
        )
        assert res.status_code == 422

    def test_excessively_large_capacity_rejected(self, client, make_organizer):
        res = client.post(
            f"{API}/events",
            json=_event_payload(capacity=2_000_000),
            headers=_headers(client, make_organizer=make_organizer),
        )
        assert res.status_code == 422

    def test_non_integer_capacity_rejected(self, client, make_organizer):
        res = client.post(
            f"{API}/events",
            json=_event_payload(capacity="many"),
            headers=_headers(client, make_organizer=make_organizer),
        )
        assert res.status_code == 422

    def test_missing_title_rejected(self, client, make_organizer):
        payload = _event_payload()
        del payload["title"]
        res = client.post(
            f"{API}/events",
            json=payload,
            headers=_headers(client, make_organizer=make_organizer),
        )
        assert res.status_code == 422

    def test_end_before_start_rejected_on_create(self, client, make_organizer):
        start = datetime(2026, 12, 10, 18, 0, tzinfo=timezone.utc)
        res = client.post(
            f"{API}/events",
            json=_event_payload(starts_at=start.isoformat(), ends_at="2026-12-10T17:00:00+00:00"),
            headers=_headers(client, make_organizer=make_organizer),
        )
        assert res.status_code == 422

    def test_end_equal_to_start_rejected(self, client, make_organizer):
        start = datetime(2026, 12, 10, 18, 0, tzinfo=timezone.utc)
        res = client.post(
            f"{API}/events",
            json=_event_payload(starts_at=start.isoformat(), ends_at=start.isoformat()),
            headers=_headers(client, make_organizer=make_organizer),
        )
        assert res.status_code == 422

    def test_valid_dates_accepted(self, client, make_organizer):
        start = datetime(2026, 12, 10, 18, 0, tzinfo=timezone.utc)
        end = datetime(2026, 12, 10, 22, 0, tzinfo=timezone.utc)
        res = client.post(
            f"{API}/events",
            json=_event_payload(starts_at=start.isoformat(), ends_at=end.isoformat()),
            headers=_headers(client, make_organizer=make_organizer),
        )
        assert res.status_code == 201


class TestEventListing:
    def test_list_events_and_total_matches_filter(self, client, make_organizer, db_session):
        from sqlalchemy import update

        from app.models.event import Event

        headers = _headers(client, make_organizer=make_organizer)
        active = client.post(
            f"{API}/events", json=_event_payload(), headers=headers
        ).json()
        inactive = client.post(
            f"{API}/events",
            json=_event_payload(title="Cancelled Fair", is_active=False),
            headers=headers,
        ).json()

        # Default listing: only active events, total must equal len(items).
        res = client.get(f"{API}/events")
        assert res.status_code == 200
        body = res.json()
        ids = [e["id"] for e in body["items"]]
        assert active["id"] in ids
        assert inactive["id"] not in ids
        assert body["total"] == len(body["items"])

        # Including inactive: both appear, total still equals len(items).
        res = client.get(f"{API}/events", params={"active_only": False})
        body = res.json()
        ids = [e["id"] for e in body["items"]]
        assert active["id"] in ids
        assert inactive["id"] in ids
        assert body["total"] == len(body["items"])

    def test_list_requires_no_auth(self, client):
        res = client.get(f"{API}/events")
        assert res.status_code == 200

    def test_event_details(self, client, make_organizer):
        headers = _headers(client, make_organizer=make_organizer)
        created = client.post(
            f"{API}/events", json=_event_payload(capacity=42), headers=headers
        ).json()
        res = client.get(f"{API}/events/{created['id']}")
        assert res.status_code == 200
        assert res.json()["capacity"] == 42
        assert res.json()["id"] == created["id"]

    def test_unknown_event_404(self, client):
        res = client.get(f"{API}/events/999999")
        assert res.status_code == 404
        assert res.json()["error"]["code"] == "not_found"

    def test_non_integer_event_id_422(self, client):
        res = client.get(f"{API}/events/abc")
        assert res.status_code == 422


class TestAvailability:
    def test_initial_availability_equals_capacity(self, client, make_organizer):
        headers = _headers(client, make_organizer=make_organizer)
        created = client.post(
            f"{API}/events", json=_event_payload(capacity=77), headers=headers
        ).json()
        res = client.get(
            f"{API}/events/{created['id']}/availability",
            headers=_headers(client, role="customer", make_organizer=make_organizer),
        )
        assert res.status_code == 200
        body = res.json()
        assert body["capacity"] == 77
        assert body["reserved_seats"] == 0
        assert body["booked_seats"] == 0
        assert body["available_seats"] == 77
        assert body["is_sold_out"] is False

    def test_pending_hold_and_booking_both_counted(
        self, client, make_organizer, db_session
    ):
        """Availability = capacity - active pending holds - confirmed bookings,
        and a confirmed hold is counted once (as a booking), never twice."""
        from app.models.booking import Booking
        from app.models.event import Event
        from app.models.user import User

        headers = _headers(client, make_organizer=make_organizer)
        created = client.post(
            f"{API}/events", json=_event_payload(capacity=100), headers=headers
        ).json()
        event = db_session.get(Event, created["id"])
        organizer = db_session.get(User, event.organizer_id)

        # One active pending hold for 2 seats.
        pending_id = _insert_pending_reservation(db_session, event.id, organizer.id, 2)

        # One hold already confirmed into a booking for 3 seats: its
        # reservation status becomes 'confirmed', so it is NOT counted as
        # pending any more (that is the double-count protection).
        confirmed_res_id = db_session.execute(
            insert(Reservation)
            .values(
                user_id=organizer.id,
                event_id=event.id,
                seats=3,
                status=ReservationStatus.CONFIRMED,
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
            )
            .returning(Reservation.id)
        ).scalar_one()
        db_session.execute(
            insert(Booking).values(
                reservation_id=confirmed_res_id,
                user_id=organizer.id,
                event_id=event.id,
                seats=3,
                status="confirmed",
            )
        )
        db_session.commit()

        res = client.get(
            f"{API}/events/{event.id}/availability", headers=headers
        )
        assert res.status_code == 200
        body = res.json()
        assert body["reserved_seats"] == 2  # only the pending hold
        assert body["booked_seats"] == 3  # confirmed booking, counted once
        assert body["available_seats"] == 95

    def test_availability_requires_auth(self, client):
        res = client.get(f"{API}/events/1/availability")
        assert res.status_code == 401

    def test_availability_unknown_event_404(self, client, make_organizer):
        res = client.get(
            f"{API}/events/999999/availability",
            headers=_headers(client, role="customer", make_organizer=make_organizer),
        )
        assert res.status_code == 404


class TestEventUpdate:
    def _create_event(self, client, make_organizer, **overrides):
        headers = _headers(client, make_organizer=make_organizer)
        created = client.post(
            f"{API}/events", json=_event_payload(**overrides), headers=headers
        ).json()
        return headers, created

    def test_owner_can_update_event(self, client, make_organizer):
        headers, created = self._create_event(client, make_organizer, capacity=100)
        res = client.patch(
            f"{API}/events/{created['id']}",
            json={"title": "Renamed", "capacity": 60},
            headers=headers,
        )
        assert res.status_code == 200
        assert res.json()["title"] == "Renamed"
        assert res.json()["capacity"] == 60

    def test_other_organizer_cannot_update_event(self, client, make_organizer):
        """Ownership check: a different organizer must not modify the event."""
        _, created = self._create_event(client, make_organizer)
        other_headers = _headers(client, make_organizer=make_organizer)
        res = client.patch(
            f"{API}/events/{created['id']}",
            json={"title": "Hijacked"},
            headers=other_headers,
        )
        assert res.status_code == 403
        assert res.json()["error"]["code"] == "forbidden"

    def test_customer_cannot_update_event(self, client, make_organizer):
        _, created = self._create_event(client, make_organizer)
        res = client.patch(
            f"{API}/events/{created['id']}",
            json={"title": "Nope"},
            headers=_headers(client, role="customer", make_organizer=make_organizer),
        )
        assert res.status_code == 403

    def test_capacity_cannot_drop_below_confirmed_bookings(
        self, client, make_organizer, db_session
    ):
        from sqlalchemy import insert, update

        from app.models.booking import Booking
        from app.models.event import Event
        from app.models.reservation import Reservation, ReservationStatus
        from app.models.user import User

        headers, created = self._create_event(client, make_organizer, capacity=100)
        event = db_session.get(Event, created["id"])
        organizer = db_session.get(User, event.organizer_id)

        res_id = _insert_pending_reservation(db_session, event.id, organizer.id, 10)
        db_session.execute(
            insert(Booking).values(
                reservation_id=res_id,
                user_id=organizer.id,
                event_id=event.id,
                seats=10,
                status="confirmed",
            )
        )
        db_session.execute(
            update(Reservation)
            .where(Reservation.id == res_id)
            .values(status=ReservationStatus.CONFIRMED)
        )
        db_session.commit()

        res = client.patch(
            f"{API}/events/{created['id']}", json={"capacity": 5}, headers=headers
        )
        assert res.status_code == 422
        assert res.json()["error"]["code"] == "validation_error"

        res = client.patch(
            f"{API}/events/{created['id']}", json={"capacity": 50}, headers=headers
        )
        assert res.status_code == 200
        assert res.json()["capacity"] == 50

    def test_capacity_cannot_drop_below_active_pending_holds(
        self, client, make_organizer, db_session
    ):
        """Even without any confirmed booking, active pending holds reserve
        capacity and must not be squeezed out by a capacity reduction."""
        from app.models.event import Event
        from app.models.user import User

        headers, created = self._create_event(client, make_organizer, capacity=100)
        event = db_session.get(Event, created["id"])
        organizer = db_session.get(User, event.organizer_id)
        _insert_pending_reservation(db_session, event.id, organizer.id, 25)

        res = client.patch(
            f"{API}/events/{created['id']}", json={"capacity": 10}, headers=headers
        )
        assert res.status_code == 422

        res = client.patch(
            f"{API}/events/{created['id']}", json={"capacity": 25}, headers=headers
        )
        assert res.status_code == 200

    def test_end_before_start_rejected_on_update(self, client, make_organizer):
        headers, created = self._create_event(
            client, make_organizer,
            starts_at=datetime(2026, 12, 10, 18, 0, tzinfo=timezone.utc).isoformat(),
            ends_at=datetime(2026, 12, 10, 22, 0, tzinfo=timezone.utc).isoformat(),
        )
        res = client.patch(
            f"{API}/events/{created['id']}",
            json={"ends_at": "2026-12-10T17:00:00+00:00"},
            headers=headers,
        )
        assert res.status_code == 422

    def test_update_unknown_event_404(self, client, make_organizer):
        res = client.patch(
            f"{API}/events/999999",
            json={"title": "X"},
            headers=_headers(client, make_organizer=make_organizer),
        )
        assert res.status_code == 404
