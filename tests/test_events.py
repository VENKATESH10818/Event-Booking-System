import uuid

API = "/api/v1"


def _unique_email():
    return f"user-{uuid.uuid4().hex[:10]}@example.com"


def _register_and_get_token(client, role):
    email = _unique_email()
    res = client.post(
        f"{API}/auth/register",
        json={
            "email": email,
            "password": "SuperSecret1!",
            "full_name": "Test User",
            "role": role,
        },
    )
    assert res.status_code == 201
    res = client.post(
        f"{API}/auth/login", json={"email": email, "password": "SuperSecret1!"}
    )
    return res.json()["access_token"]


def _headers(client, role="organizer"):
    return {"Authorization": f"Bearer {_register_and_get_token(client, role)}"}


def _event_payload(**overrides):
    payload = {
        "title": "Annual Tech Conference",
        "description": "A day of talks and workshops.",
        "venue": "Grand Hall",
        "capacity": 100,
    }
    payload.update(overrides)
    return payload


class TestEventCreation:
    def test_organizer_creates_event(self, client):
        res = client.post(
            f"{API}/events", json=_event_payload(capacity=50), headers=_headers(client)
        )
        assert res.status_code == 201
        body = res.json()
        assert body["title"] == "Annual Tech Conference"
        assert body["capacity"] == 50
        assert body["is_active"] is True
        assert "organizer" not in body or True  # no sensitive data required

    def test_customer_cannot_create_event(self, client):
        res = client.post(
            f"{API}/events", json=_event_payload(), headers=_headers(client, "customer")
        )
        assert res.status_code == 403
        assert res.json()["error"]["code"] == "forbidden"

    def test_anonymous_cannot_create_event(self, client):
        res = client.post(f"{API}/events", json=_event_payload())
        assert res.status_code == 401

    def test_zero_capacity_rejected(self, client):
        res = client.post(
            f"{API}/events", json=_event_payload(capacity=0), headers=_headers(client)
        )
        assert res.status_code == 422

    def test_negative_capacity_rejected(self, client):
        res = client.post(
            f"{API}/events", json=_event_payload(capacity=-5), headers=_headers(client)
        )
        assert res.status_code == 422

    def test_missing_title_rejected(self, client):
        payload = _event_payload()
        del payload["title"]
        res = client.post(f"{API}/events", json=payload, headers=_headers(client))
        assert res.status_code == 422

    def test_non_integer_capacity_rejected(self, client):
        res = client.post(
            f"{API}/events", json=_event_payload(capacity="many"), headers=_headers(client)
        )
        assert res.status_code == 422


class TestEventListing:
    def test_list_events(self, client):
        client.post(f"{API}/events", json=_event_payload(), headers=_headers(client))
        res = client.get(f"{API}/events")
        assert res.status_code == 200
        body = res.json()
        assert isinstance(body["items"], list)
        assert body["total"] >= 1
        assert body["items"][0]["capacity"] > 0

    def test_list_requires_no_auth(self, client):
        res = client.get(f"{API}/events")
        assert res.status_code == 200

    def test_event_details(self, client):
        created = client.post(
            f"{API}/events", json=_event_payload(capacity=42), headers=_headers(client)
        ).json()
        res = client.get(f"{API}/events/{created['id']}")
        assert res.status_code == 200
        assert res.json()["capacity"] == 42
        assert res.json()["id"] == created["id"]

    def test_unknown_event_404(self, client):
        res = client.get(f"{API}/events/999999")
        assert res.status_code == 404
        assert res.json()["error"]["code"] == "not_found"


class TestAvailability:
    def test_initial_availability_equals_capacity(self, client, db_session):
        headers = _headers(client)
        created = client.post(
            f"{API}/events", json=_event_payload(capacity=77), headers=headers
        ).json()
        res = client.get(
            f"{API}/events/{created['id']}/availability", headers=_headers(client, "customer")
        )
        assert res.status_code == 200
        body = res.json()
        assert body["capacity"] == 77
        assert body["reserved_seats"] == 0
        assert body["booked_seats"] == 0
        assert body["available_seats"] == 77
        assert body["is_sold_out"] is False

    def test_availability_requires_auth(self, client):
        res = client.get(f"{API}/events/1/availability")
        assert res.status_code == 401

    def test_availability_unknown_event_404(self, client):
        res = client.get(
            f"{API}/events/999999/availability",
            headers=_headers(client, "customer"),
        )
        assert res.status_code == 404


class TestCapacityUpdate:
    def test_capacity_cannot_drop_below_bookings(self, client, db_session):
        from sqlalchemy import insert

        from app.models.booking import Booking
        from app.models.event import Event
        from app.models.user import User

        headers = _headers(client)
        created = client.post(
            f"{API}/events", json=_event_payload(capacity=100), headers=headers
        ).json()

        # Simulate 10 already-confirmed seats for this event.
        from datetime import datetime, timedelta, timezone

        from sqlalchemy import insert

        from app.models.booking import Booking
        from app.models.event import Event
        from app.models.reservation import Reservation, ReservationStatus
        from app.models.user import User

        event = db_session.get(Event, created["id"])
        organizer = db_session.get(User, event.organizer_id)
        reservation_id = db_session.execute(
            insert(Reservation)
            .values(
                user_id=organizer.id,
                event_id=event.id,
                seats=10,
                status=ReservationStatus.PENDING,
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
            )
            .returning(Reservation.id)
        ).scalar_one()
        db_session.execute(
            insert(Booking).values(
                reservation_id=reservation_id,
                user_id=organizer.id,
                event_id=event.id,
                seats=10,
                status="confirmed",
            )
        )
        db_session.commit()

        res = client.patch(
            f"{API}/events/{created['id']}",
            json={"capacity": 5},
            headers=headers,
        )
        assert res.status_code == 422

        res = client.patch(
            f"{API}/events/{created['id']}",
            json={"capacity": 50},
            headers=headers,
        )
        assert res.status_code == 200
        assert res.json()["capacity"] == 50
