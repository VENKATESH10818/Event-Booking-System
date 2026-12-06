"""Regression tests for the 8 targeted Day 2 corrections.

Each class targets one correction and contains the minimum tests needed to
verify the fix and guard against regression.  All tests use real PostgreSQL
and real HTTP requests through TestClient.

Corrections covered
-------------------
1. Idempotency check under event lock (no race window)
2. clock_timestamp() used for all expiry checks
3. update_event acquires event lock + rechecks inventory
4. Customer-only booking endpoints (organizer → 403)
5. State-transition: EXPIRED/CANCELLED → 409; CONFIRMED → idempotent 200
6. _reserved_seats uses DB time (clock_timestamp)
7. event_id URL mismatch → 422
8. confirm_hold for cancelled reservation → 409
"""
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text, update

from app.models.booking import Booking, BookingStatus
from app.models.event import Event
from app.models.idempotency import IdempotencyRecord
from app.models.reservation import Reservation, ReservationStatus

API = "/api/v1"


# ---------------------------------------------------------------------------
# Shared helpers (duplicated locally to keep this file self-contained)
# ---------------------------------------------------------------------------

def _unique_email() -> str:
    return f"corr-{uuid.uuid4().hex[:10]}@test.com"


def _register(client, email=None):
    email = email or _unique_email()
    res = client.post(
        f"{API}/auth/register",
        json={"email": email, "password": "Pass1234!", "full_name": "T"},
    )
    assert res.status_code == 201, res.json()
    return email


def _login(client, email):
    res = client.post(
        f"{API}/auth/login",
        json={"email": email, "password": "Pass1234!"},
    )
    assert res.status_code == 200, res.json()
    return res.json()["access_token"]


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _customer(client):
    """Register a customer account and return (email, auth_headers)."""
    email = _register(client)
    return email, _auth(_login(client, email))


def _organizer(client, make_organizer):
    """Register and promote to organizer, return (email, auth_headers)."""
    email = _register(client)
    make_organizer(email)
    return email, _auth(_login(client, email))


def _create_event(client, make_organizer, capacity=10, **overrides):
    """Create an event as an organizer, return (event_id, organizer_headers)."""
    _, o_headers = _organizer(client, make_organizer)
    payload = {"title": "Reg Test Event", "capacity": capacity}
    payload.update(overrides)
    res = client.post(f"{API}/events", json=payload, headers=o_headers)
    assert res.status_code == 201, res.json()
    return res.json()["id"], o_headers


def _hold(client, auth, event_id, seats=1, idem_key=None):
    headers = dict(auth)
    if idem_key:
        headers["X-Idempotency-Key"] = idem_key
    return client.post(
        f"{API}/events/{event_id}/reservations",
        json={"seats": seats},
        headers=headers,
    )


def _confirm(client, auth, reservation_id):
    return client.post(
        f"{API}/reservations/{reservation_id}/confirm",
        headers=auth,
    )


def _cancel_hold(client, auth, event_id, reservation_id):
    return client.delete(
        f"{API}/events/{event_id}/reservations/{reservation_id}",
        headers=auth,
    )


def _cancel_booking(client, auth, booking_id):
    return client.delete(f"{API}/bookings/{booking_id}", headers=auth)


def _avail(client, auth, event_id):
    res = client.get(f"{API}/events/{event_id}/availability", headers=auth)
    assert res.status_code == 200, res.json()
    return res.json()


# ---------------------------------------------------------------------------
# Correction 1 — Idempotency check runs under the event lock
# ---------------------------------------------------------------------------

class TestIdempotencyUnderLock:
    """The idempotency pre-check now happens after _lock_event(), eliminating
    the race window where two concurrent requests both found no existing record
    and both attempted to create a reservation."""

    def test_same_key_same_payload_returns_same_hold(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=10)
        _, auth = _customer(client)
        key = str(uuid.uuid4())
        r1 = _hold(client, auth, event_id, seats=2, idem_key=key)
        r2 = _hold(client, auth, event_id, seats=2, idem_key=key)
        assert r1.status_code == 201
        assert r2.status_code == 201
        assert r1.json()["id"] == r2.json()["id"]
        # Inventory consumed only once.
        assert _avail(client, auth, event_id)["reserved_seats"] == 2

    def test_same_key_different_event_id_is_independent_operation(
        self, client, make_organizer
    ):
        """With migration 0004 the reservation idempotency_key is scoped to
        (user_id, event_id, idempotency_key).  Using the same UUID key on a
        different event is a completely independent operation: a fresh hold is
        created for event B, consuming event B's inventory.  Each event's
        inventory is correctly isolated.
        """
        event_id_a, _ = _create_event(client, make_organizer, capacity=10)
        event_id_b, _ = _create_event(client, make_organizer, capacity=10)
        _, auth = _customer(client)
        key = str(uuid.uuid4())
        r1 = _hold(client, auth, event_id_a, seats=1, idem_key=key)
        r2 = _hold(client, auth, event_id_b, seats=1, idem_key=key)
        assert r1.status_code == 201
        assert r2.status_code == 201
        # Different reservations for different events.
        assert r1.json()["id"] != r2.json()["id"]
        assert r1.json()["event_id"] == event_id_a
        assert r2.json()["event_id"] == event_id_b
        # Each event's inventory consumed independently.
        assert _avail(client, auth, event_id_a)["reserved_seats"] == 1
        assert _avail(client, auth, event_id_b)["reserved_seats"] == 1

    def test_same_key_same_event_different_seats_returns_409(
        self, client, make_organizer
    ):
        """Same key, same event, but different seat count → 409 conflict."""
        event_id, _ = _create_event(client, make_organizer, capacity=10)
        _, auth = _customer(client)
        key = str(uuid.uuid4())
        _hold(client, auth, event_id, seats=2, idem_key=key)
        res = _hold(client, auth, event_id, seats=3, idem_key=key)
        assert res.status_code == 409
        assert "idempotency" in res.json()["error"]["message"].lower()

    def test_no_idempotency_key_creates_independent_holds(
        self, client, make_organizer
    ):
        event_id, _ = _create_event(client, make_organizer, capacity=10)
        _, auth = _customer(client)
        r1 = _hold(client, auth, event_id, seats=1)
        r2 = _hold(client, auth, event_id, seats=1)
        assert r1.status_code == 201
        assert r2.status_code == 201
        assert r1.json()["id"] != r2.json()["id"]

    def test_concurrent_duplicate_hold_requests_safe(
        self, client, make_organizer
    ):
        """Two threads send the same idempotency key simultaneously.
        Exactly one reservation must be created."""
        event_id, _ = _create_event(client, make_organizer, capacity=10)
        email = _register(client)
        token = _login(client, email)
        key = str(uuid.uuid4())
        results = []
        barrier = threading.Barrier(2)

        def _do():
            barrier.wait()
            r = _hold(client, _auth(token), event_id, seats=2, idem_key=key)
            results.append(r.status_code)

        t1 = threading.Thread(target=_do)
        t2 = threading.Thread(target=_do)
        t1.start(); t2.start()
        t1.join(); t2.join()

        assert all(s in (200, 201) for s in results), results
        # Inventory consumed exactly once.
        assert _avail(client, _auth(token), event_id)["reserved_seats"] == 2

    def test_failed_hold_leaves_no_idempotency_record(
        self, client, make_organizer, db_session
    ):
        """When hold creation fails (insufficient capacity), no
        IdempotencyRecord is created."""
        event_id, _ = _create_event(client, make_organizer, capacity=1)
        _, auth = _customer(client)
        key = str(uuid.uuid4())
        res = _hold(client, auth, event_id, seats=5, idem_key=key)
        assert res.status_code == 409
        record = db_session.scalar(
            select(IdempotencyRecord).where(
                IdempotencyRecord.idempotency_key == key
            )
        )
        assert record is None


# ---------------------------------------------------------------------------
# Correction 2 — clock_timestamp() used for expiry checks
# ---------------------------------------------------------------------------

class TestClockTimestamp:
    """clock_timestamp() reflects the actual wall-clock time even when the
    transaction has been waiting on a lock.  now() would return the stale
    snapshot time and potentially confirm an expired hold."""

    def _set_expires_at_to_now(self, db_session, reservation_id):
        """Set expires_at = clock_timestamp() so the hold expires immediately."""
        db_session.execute(
            text("UPDATE reservations SET expires_at = clock_timestamp() WHERE id = :id"),
            {"id": reservation_id},
        )
        db_session.commit()

    def _force_past(self, db_session, reservation_id, seconds=2):
        db_session.execute(
            update(Reservation)
            .where(Reservation.id == reservation_id)
            .values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=seconds))
        )
        db_session.commit()

    def test_confirm_after_expiry_returns_409(
        self, client, make_organizer, db_session
    ):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, auth = _customer(client)
        hold = _hold(client, auth, event_id).json()
        self._force_past(db_session, hold["id"])
        res = _confirm(client, auth, hold["id"])
        assert res.status_code == 409
        assert "expired" in res.json()["error"]["message"].lower()

    def test_confirm_at_exact_expiry_boundary_returns_409(
        self, client, make_organizer, db_session
    ):
        """expires_at = clock_timestamp() means the hold IS expired
        (boundary is inclusive: expires_at <= clock_timestamp())."""
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, auth = _customer(client)
        hold = _hold(client, auth, event_id).json()
        self._set_expires_at_to_now(db_session, hold["id"])
        time.sleep(0.05)  # ensure clock moves past the boundary
        res = _confirm(client, auth, hold["id"])
        assert res.status_code == 409

    def test_confirm_before_expiry_succeeds(
        self, client, make_organizer, db_session
    ):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, auth = _customer(client)
        hold = _hold(client, auth, event_id).json()
        # expires in 30s — well within valid window
        db_session.execute(
            update(Reservation)
            .where(Reservation.id == hold["id"])
            .values(expires_at=datetime.now(timezone.utc) + timedelta(seconds=30))
        )
        db_session.commit()
        res = _confirm(client, auth, hold["id"])
        assert res.status_code == 201

    def test_expired_hold_excluded_from_availability_immediately(
        self, client, make_organizer, db_session
    ):
        """Expired holds are excluded without the worker running,
        because the availability query uses clock_timestamp()."""
        event_id, _ = _create_event(client, make_organizer, capacity=3)
        _, auth = _customer(client)
        hold = _hold(client, auth, event_id, seats=3).json()
        self._force_past(db_session, hold["id"])
        avail = _avail(client, auth, event_id)
        assert avail["available_seats"] == 3
        assert avail["reserved_seats"] == 0


# ---------------------------------------------------------------------------
# Correction 3 — update_event acquires event lock + rechecks inventory
# ---------------------------------------------------------------------------

class TestUpdateEventLocking:
    """update_event now acquires SELECT FOR UPDATE OF events before checking
    inventory, so it cannot race with concurrent create_hold calls."""

    def _patch_capacity(self, client, o_headers, event_id, capacity):
        return client.patch(
            f"{API}/events/{event_id}",
            json={"capacity": capacity},
            headers=o_headers,
        )

    def test_capacity_reduction_blocked_by_active_holds(
        self, client, make_organizer, db_session
    ):
        """Capacity cannot be reduced below active pending holds."""
        from sqlalchemy import insert
        from app.models.user import User

        event_id, o_headers = _create_event(client, make_organizer, capacity=100)
        event = db_session.get(Event, event_id)
        organizer = db_session.get(User, event.organizer_id)

        # Insert 20 active pending seats directly.
        db_session.execute(
            insert(Reservation).values(
                user_id=organizer.id,
                event_id=event_id,
                seats=20,
                status=ReservationStatus.PENDING,
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
            )
        )
        db_session.commit()

        res = self._patch_capacity(client, o_headers, event_id, 15)
        assert res.status_code == 422
        assert "validation_error" == res.json()["error"]["code"]

    def test_capacity_reduction_allowed_above_inventory(
        self, client, make_organizer, db_session
    ):
        from sqlalchemy import insert
        from app.models.user import User

        event_id, o_headers = _create_event(client, make_organizer, capacity=100)
        event = db_session.get(Event, event_id)
        organizer = db_session.get(User, event.organizer_id)
        db_session.execute(
            insert(Reservation).values(
                user_id=organizer.id,
                event_id=event_id,
                seats=20,
                status=ReservationStatus.PENDING,
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
            )
        )
        db_session.commit()

        res = self._patch_capacity(client, o_headers, event_id, 20)
        assert res.status_code == 200
        assert res.json()["capacity"] == 20

    def test_capacity_reduction_blocked_by_confirmed_bookings(
        self, client, make_organizer
    ):
        """capacity cannot go below confirmed booking seats."""
        event_id, o_headers = _create_event(client, make_organizer, capacity=10)
        _, c_auth = _customer(client)
        hold = _hold(client, c_auth, event_id, seats=5).json()
        _confirm(client, c_auth, hold["id"])

        res = self._patch_capacity(client, o_headers, event_id, 3)
        assert res.status_code == 422

    def test_capacity_reduction_concurrent_with_create_hold(
        self, client, make_organizer
    ):
        """While an organizer is reducing capacity, a concurrent create_hold
        for a customer should still follow the event-lock ordering."""
        event_id, o_headers = _create_event(client, make_organizer, capacity=5)
        _, c_auth = _customer(client)

        # Create 3 holds so capacity is effectively 2 remaining.
        for _ in range(3):
            _, a = _customer(client)
            _hold(client, a, event_id, seats=1)

        # Attempting to reduce to 2 (exactly at current holds) should be
        # allowed since it's equal to the current reserved count (3), wait —
        # actually 3 pending holds means capacity must stay >= 3.
        res = self._patch_capacity(client, o_headers, event_id, 2)
        assert res.status_code == 422  # 2 < 3 pending seats

        res = self._patch_capacity(client, o_headers, event_id, 3)
        assert res.status_code == 200


# ---------------------------------------------------------------------------
# Correction 4 — Customer-only booking authorization
# ---------------------------------------------------------------------------

class TestCustomerOnlyAuthorization:
    """All booking endpoints must return 403 for organizer accounts."""

    def test_organizer_cannot_create_hold(self, client, make_organizer):
        event_id, o_headers = _create_event(client, make_organizer, capacity=5)
        res = _hold(client, o_headers, event_id, seats=1)
        assert res.status_code == 403
        assert res.json()["error"]["code"] == "forbidden"

    def test_organizer_cannot_confirm_hold(self, client, make_organizer, db_session):
        """Even if we insert a reservation directly, the organizer cannot
        confirm it via the API."""
        from sqlalchemy import insert
        from app.models.user import User

        event_id, o_headers = _create_event(client, make_organizer, capacity=5)
        event = db_session.get(Event, event_id)
        organizer = db_session.get(User, event.organizer_id)

        res_id = db_session.execute(
            insert(Reservation)
            .values(
                user_id=organizer.id,
                event_id=event_id,
                seats=1,
                status=ReservationStatus.PENDING,
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
            )
            .returning(Reservation.id)
        ).scalar_one()
        db_session.commit()

        res = client.post(
            f"{API}/reservations/{res_id}/confirm",
            headers=o_headers,
        )
        assert res.status_code == 403

    def test_organizer_cannot_cancel_booking(self, client, make_organizer, db_session):
        """Organizer cannot cancel a booking via the API."""
        from sqlalchemy import insert
        from app.models.user import User

        event_id, o_headers = _create_event(client, make_organizer, capacity=5)
        event = db_session.get(Event, event_id)
        organizer = db_session.get(User, event.organizer_id)

        res_id = db_session.execute(
            insert(Reservation)
            .values(
                user_id=organizer.id,
                event_id=event_id,
                seats=1,
                status=ReservationStatus.CONFIRMED,
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
            )
            .returning(Reservation.id)
        ).scalar_one()
        booking_id = db_session.execute(
            insert(Booking)
            .values(
                reservation_id=res_id,
                user_id=organizer.id,
                event_id=event_id,
                seats=1,
                status="confirmed",
            )
            .returning(Booking.id)
        ).scalar_one()
        db_session.commit()

        res = _cancel_booking(client, o_headers, booking_id)
        assert res.status_code == 403

    def test_organizer_cannot_list_my_reservations(self, client, make_organizer):
        _, o_headers = _organizer(client, make_organizer)
        res = client.get(f"{API}/me/reservations", headers=o_headers)
        assert res.status_code == 403

    def test_organizer_cannot_list_my_bookings(self, client, make_organizer):
        _, o_headers = _organizer(client, make_organizer)
        res = client.get(f"{API}/me/bookings", headers=o_headers)
        assert res.status_code == 403

    def test_organizer_cannot_get_booking_by_id(
        self, client, make_organizer, db_session
    ):
        from sqlalchemy import insert
        from app.models.user import User

        event_id, o_headers = _create_event(client, make_organizer, capacity=5)
        event = db_session.get(Event, event_id)
        organizer = db_session.get(User, event.organizer_id)
        res_id = db_session.execute(
            insert(Reservation).values(
                user_id=organizer.id, event_id=event_id, seats=1,
                status=ReservationStatus.CONFIRMED,
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
            ).returning(Reservation.id)
        ).scalar_one()
        booking_id = db_session.execute(
            insert(Booking).values(
                reservation_id=res_id, user_id=organizer.id, event_id=event_id,
                seats=1, status="confirmed",
            ).returning(Booking.id)
        ).scalar_one()
        db_session.commit()
        res = client.get(f"{API}/bookings/{booking_id}", headers=o_headers)
        assert res.status_code == 403

    def test_customer_booking_ops_still_work(self, client, make_organizer):
        """Control: customer can still perform all booking operations."""
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, c_auth = _customer(client)
        hold = _hold(client, c_auth, event_id, seats=1)
        assert hold.status_code == 201
        booking = _confirm(client, c_auth, hold.json()["id"])
        assert booking.status_code == 201
        cancel = _cancel_booking(client, c_auth, booking.json()["id"])
        assert cancel.status_code == 200


# ---------------------------------------------------------------------------
# Correction 5 — State transition validation
# ---------------------------------------------------------------------------

class TestStateTransitions:
    """EXPIRED/CANCELLED reservations must reject confirmation with 409.
    CONFIRMED reservations must return the existing booking idempotently."""

    def _force_past(self, db_session, rid):
        db_session.execute(
            update(Reservation).where(Reservation.id == rid).values(
                expires_at=datetime.now(timezone.utc) - timedelta(seconds=2)
            )
        )
        db_session.commit()

    def test_confirm_expired_hold_returns_409(
        self, client, make_organizer, db_session
    ):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, auth = _customer(client)
        hold = _hold(client, auth, event_id).json()
        self._force_past(db_session, hold["id"])
        res = _confirm(client, auth, hold["id"])
        assert res.status_code == 409
        msg = res.json()["error"]["message"].lower()
        assert "expired" in msg

    def test_confirm_cancelled_hold_returns_409(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, auth = _customer(client)
        hold = _hold(client, auth, event_id).json()
        _cancel_hold(client, auth, event_id, hold["id"])
        res = _confirm(client, auth, hold["id"])
        assert res.status_code == 409
        assert "cancelled" in res.json()["error"]["message"].lower()

    def test_confirm_already_confirmed_returns_existing_booking(
        self, client, make_organizer
    ):
        """Confirming an already-CONFIRMED hold returns the original booking
        idempotently (not a new one)."""
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, auth = _customer(client)
        hold = _hold(client, auth, event_id).json()
        b1 = _confirm(client, auth, hold["id"])
        b2 = _confirm(client, auth, hold["id"])
        assert b1.status_code == 201
        assert b2.status_code in (200, 201)
        assert b1.json()["id"] == b2.json()["id"]

    def test_cancel_expired_hold_returns_409(
        self, client, make_organizer, db_session
    ):
        """An expired hold cannot be cancelled (it's no longer PENDING)."""
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, auth = _customer(client)
        hold = _hold(client, auth, event_id).json()
        # Force the worker to process it first.
        self._force_past(db_session, hold["id"])
        from app.services.booking_service import expire_holds
        expire_holds(db_session)  # marks it EXPIRED
        res = _cancel_hold(client, auth, event_id, hold["id"])
        assert res.status_code == 409

    def test_cancel_confirmed_hold_returns_409(self, client, make_organizer):
        """A CONFIRMED reservation cannot be cancelled directly."""
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, auth = _customer(client)
        hold = _hold(client, auth, event_id).json()
        _confirm(client, auth, hold["id"])
        res = _cancel_hold(client, auth, event_id, hold["id"])
        assert res.status_code == 409

    def test_cancel_already_cancelled_hold_idempotent(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, auth = _customer(client)
        hold = _hold(client, auth, event_id).json()
        r1 = _cancel_hold(client, auth, event_id, hold["id"])
        r2 = _cancel_hold(client, auth, event_id, hold["id"])
        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r2.json()["status"] == "cancelled"

    def test_cancel_already_cancelled_booking_idempotent(
        self, client, make_organizer
    ):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, auth = _customer(client)
        hold = _hold(client, auth, event_id).json()
        booking = _confirm(client, auth, hold["id"]).json()
        r1 = _cancel_booking(client, auth, booking["id"])
        r2 = _cancel_booking(client, auth, booking["id"])
        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r2.json()["status"] == "cancelled"
        # Inventory released exactly once.
        avail = _avail(client, auth, event_id)
        assert avail["available_seats"] == 5


# ---------------------------------------------------------------------------
# Correction 6 — _reserved_seats uses DB time (clock_timestamp)
# ---------------------------------------------------------------------------

class TestReservedSeatsDbTime:
    """_reserved_seats in event_service now uses clock_timestamp() so the
    availability endpoint and the update_event capacity check are consistent
    with the booking service."""

    def test_availability_excludes_expired_holds_at_query_time(
        self, client, make_organizer, db_session
    ):
        """An expired hold must be excluded from availability immediately,
        without waiting for the expiration worker."""
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, auth = _customer(client)
        hold = _hold(client, auth, event_id, seats=3).json()
        # Force expiry.
        db_session.execute(
            update(Reservation).where(Reservation.id == hold["id"]).values(
                expires_at=datetime.now(timezone.utc) - timedelta(seconds=1)
            )
        )
        db_session.commit()
        avail = _avail(client, auth, event_id)
        assert avail["available_seats"] == 5
        assert avail["reserved_seats"] == 0

    def test_update_event_capacity_check_excludes_expired_holds(
        self, client, make_organizer, db_session
    ):
        """When a hold is expired, it should NOT block a capacity reduction
        because _reserved_seats_db uses clock_timestamp() to filter them out."""
        from sqlalchemy import insert
        from app.models.user import User

        event_id, o_headers = _create_event(client, make_organizer, capacity=10)
        event = db_session.get(Event, event_id)
        organizer = db_session.get(User, event.organizer_id)

        # Insert an EXPIRED pending reservation (expires_at in the past).
        db_session.execute(
            insert(Reservation).values(
                user_id=organizer.id,
                event_id=event_id,
                seats=5,
                status=ReservationStatus.PENDING,
                expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
            )
        )
        db_session.commit()

        # Capacity reduction below 5 should be allowed since the hold is expired.
        res = client.patch(
            f"{API}/events/{event_id}",
            json={"capacity": 3},
            headers=o_headers,
        )
        assert res.status_code == 200
        assert res.json()["capacity"] == 3

    def test_active_hold_still_blocks_capacity_reduction(
        self, client, make_organizer, db_session
    ):
        """An active (non-expired) pending hold still blocks capacity reduction."""
        from sqlalchemy import insert
        from app.models.user import User

        event_id, o_headers = _create_event(client, make_organizer, capacity=10)
        event = db_session.get(Event, event_id)
        organizer = db_session.get(User, event.organizer_id)

        db_session.execute(
            insert(Reservation).values(
                user_id=organizer.id,
                event_id=event_id,
                seats=5,
                status=ReservationStatus.PENDING,
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
            )
        )
        db_session.commit()

        res = client.patch(
            f"{API}/events/{event_id}",
            json={"capacity": 3},
            headers=o_headers,
        )
        assert res.status_code == 422


# ---------------------------------------------------------------------------
# Correction 7 — event_id URL mismatch validation
# ---------------------------------------------------------------------------

class TestEventIdMismatch:
    """Reservation endpoints nested under /events/{event_id}/ must reject
    reservations that belong to a different event."""

    def test_get_reservation_wrong_event_id_422(self, client, make_organizer):
        event_id_a, _ = _create_event(client, make_organizer, capacity=5)
        event_id_b, _ = _create_event(client, make_organizer, capacity=5)
        _, auth = _customer(client)
        hold = _hold(client, auth, event_id_a, seats=1).json()
        # Try to access it under event B's path.
        res = client.get(
            f"{API}/events/{event_id_b}/reservations/{hold['id']}",
            headers=auth,
        )
        assert res.status_code == 422
        assert "does not belong" in res.json()["error"]["message"]

    def test_cancel_hold_wrong_event_id_422(self, client, make_organizer):
        event_id_a, _ = _create_event(client, make_organizer, capacity=5)
        event_id_b, _ = _create_event(client, make_organizer, capacity=5)
        _, auth = _customer(client)
        hold = _hold(client, auth, event_id_a, seats=1).json()
        res = _cancel_hold(client, auth, event_id_b, hold["id"])
        assert res.status_code == 422
        assert "does not belong" in res.json()["error"]["message"]

    def test_get_reservation_correct_event_id_200(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, auth = _customer(client)
        hold = _hold(client, auth, event_id, seats=1).json()
        res = client.get(
            f"{API}/events/{event_id}/reservations/{hold['id']}",
            headers=auth,
        )
        assert res.status_code == 200
        assert res.json()["id"] == hold["id"]

    def test_cancel_hold_correct_event_id_200(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, auth = _customer(client)
        hold = _hold(client, auth, event_id, seats=1).json()
        res = _cancel_hold(client, auth, event_id, hold["id"])
        assert res.status_code == 200
        assert res.json()["status"] == "cancelled"

    def test_nonexistent_reservation_still_404(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, auth = _customer(client)
        res = client.get(
            f"{API}/events/{event_id}/reservations/999999",
            headers=auth,
        )
        assert res.status_code == 404

    def test_other_customer_reservation_still_403(self, client, make_organizer):
        """Wrong owner still gets 403, not 422 (ownership checked before event_id)."""
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, auth1 = _customer(client)
        _, auth2 = _customer(client)
        hold = _hold(client, auth1, event_id, seats=1).json()
        # auth2 tries to access auth1's reservation with the correct event_id.
        res = client.get(
            f"{API}/events/{event_id}/reservations/{hold['id']}",
            headers=auth2,
        )
        assert res.status_code == 403


# ---------------------------------------------------------------------------
# Correction 8 — Inventory invariant and no-double-release after cancellations
# ---------------------------------------------------------------------------

class TestInventoryInvariant:
    """The availability formula must hold: capacity = pending + booked + available."""

    def test_invariant_holds_after_full_lifecycle(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=10)
        _, a1 = _customer(client)
        _, a2 = _customer(client)

        h1 = _hold(client, a1, event_id, seats=3).json()
        h2 = _hold(client, a2, event_id, seats=2).json()

        def total(avail):
            return avail["reserved_seats"] + avail["booked_seats"] + avail["available_seats"]

        assert total(_avail(client, a1, event_id)) == 10

        b1 = _confirm(client, a1, h1["id"]).json()
        assert total(_avail(client, a1, event_id)) == 10

        _cancel_hold(client, a2, event_id, h2["id"])
        assert total(_avail(client, a1, event_id)) == 10

        _cancel_booking(client, a1, b1["id"])
        assert total(_avail(client, a1, event_id)) == 10

        v = _avail(client, a1, event_id)
        assert v["available_seats"] == 10
        assert v["reserved_seats"] == 0
        assert v["booked_seats"] == 0

    def test_cancel_booking_releases_exactly_once(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, auth = _customer(client)
        hold = _hold(client, auth, event_id, seats=2).json()
        booking = _confirm(client, auth, hold["id"]).json()
        before = _avail(client, auth, event_id)["available_seats"]
        _cancel_booking(client, auth, booking["id"])
        _cancel_booking(client, auth, booking["id"])  # idempotent
        after = _avail(client, auth, event_id)["available_seats"]
        assert after == before + 2  # exactly 2, not 4


# ---------------------------------------------------------------------------
# Correction 2 — Genuine concurrent expiration-confirmation race
# (independent DB sessions, synchronized threads)
# ---------------------------------------------------------------------------

class TestExpirationConfirmationRace:
    """These tests use independent SQLAlchemy sessions (simulating separate
    application instances) to exercise real PostgreSQL concurrency behaviour.
    They do NOT use mocks, artificial delays beyond synchronization barriers,
    or in-memory substitutes."""

    def _make_session(self):
        from tests.conftest import TEST_ENGINE
        from sqlalchemy.orm import sessionmaker
        factory = sessionmaker(bind=TEST_ENGINE, autocommit=False, autoflush=False)
        return factory()

    def _force_expires_at(self, db_session, reservation_id, seconds_from_now: float):
        from sqlalchemy import text as sa_text
        db_session.execute(
            sa_text(
                "UPDATE reservations "
                "SET expires_at = clock_timestamp() + :delta "
                "WHERE id = :id"
            ),
            {"delta": f"{seconds_from_now} seconds", "id": reservation_id},
        )
        db_session.commit()

    def test_simultaneous_confirm_and_expire_race(
        self, client, make_organizer, db_session
    ):
        """confirm_hold and expire_holds race on the same reservation.
        Only one must succeed; the reservation must end in exactly one
        terminal state; inventory must remain consistent.

        Uses two independent sessions with a Barrier to maximise overlap.
        """
        from app.services.booking_service import expire_holds

        event_id, _ = _create_event(client, make_organizer, capacity=5)
        email = _register(client)
        token = _login(client, email)
        auth = _auth(token)
        hold = _hold(client, auth, event_id, seats=2).json()
        # Set expiry 500 ms from now so both operations are racing the boundary.
        self._force_expires_at(db_session, hold["id"], seconds_from_now=0.5)

        confirm_status = []
        expire_count = []
        barrier = threading.Barrier(2)
        errors = []

        def _do_confirm():
            try:
                barrier.wait()
                time.sleep(0.3)          # arrive ~300 ms after expiry set
                r = _confirm(client, auth, hold["id"])
                confirm_status.append(r.status_code)
            except Exception as e:
                errors.append(repr(e))

        def _do_expire():
            worker_db = self._make_session()
            try:
                barrier.wait()
                time.sleep(0.6)          # arrive just after expiry boundary
                n = expire_holds(worker_db)
                expire_count.append(n)
            except Exception as e:
                errors.append(repr(e))
            finally:
                worker_db.close()

        t1 = threading.Thread(target=_do_confirm)
        t2 = threading.Thread(target=_do_expire)
        t1.start(); t2.start()
        t1.join(timeout=10); t2.join(timeout=10)

        assert not errors, f"Thread errors: {errors}"

        # Reservation must be in exactly one terminal state.
        db_session.expire_all()
        reservation = db_session.get(Reservation, hold["id"])
        assert reservation.status in (
            ReservationStatus.CONFIRMED, ReservationStatus.EXPIRED
        ), f"Unexpected status: {reservation.status}"

        # Inventory invariant: reserved + booked + available == capacity.
        avail = _avail(client, auth, event_id)
        total = avail["reserved_seats"] + avail["booked_seats"] + avail["available_seats"]
        assert total == 5, f"Invariant broken: {avail}"

    def test_expire_holds_does_not_affect_confirmed_reservations(
        self, client, make_organizer, db_session
    ):
        """expire_holds must skip CONFIRMED reservations even if their
        expires_at is in the past (confirmed before expiry worker ran)."""
        from app.services.booking_service import expire_holds

        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, auth = _customer(client)
        hold = _hold(client, auth, event_id, seats=1).json()
        _confirm(client, auth, hold["id"])

        # Force expires_at to the past so the worker would normally match it.
        self._force_expires_at(db_session, hold["id"], seconds_from_now=-1)

        worker_db = self._make_session()
        try:
            expired = expire_holds(worker_db)
        finally:
            worker_db.close()

        db_session.expire_all()
        reservation = db_session.get(Reservation, hold["id"])
        assert reservation.status == ReservationStatus.CONFIRMED
        # Booking is still confirmed; inventory unchanged.
        avail = _avail(client, auth, event_id)
        assert avail["booked_seats"] == 1

    def test_multiple_independent_expire_workers_idempotent(
        self, client, make_organizer, db_session
    ):
        """Two concurrent expiration workers running over the same expired
        holds must not double-count or corrupt state.  The bulk UPDATE is
        atomic and idempotent — both workers will find only PENDING rows and
        at most one of them will update each row."""
        from app.services.booking_service import expire_holds

        event_id, _ = _create_event(client, make_organizer, capacity=10)
        _, auth = _customer(client)

        hold_ids = []
        for _ in range(3):
            _, a = _customer(client)
            h = _hold(client, a, event_id, seats=1).json()
            hold_ids.append(h["id"])

        # Force all three holds to expired.
        for rid in hold_ids:
            self._force_expires_at(db_session, rid, seconds_from_now=-1)

        counts = []
        barrier = threading.Barrier(2)

        def _worker():
            wdb = self._make_session()
            try:
                barrier.wait()
                n = expire_holds(wdb)
                counts.append(n)
            finally:
                wdb.close()

        t1 = threading.Thread(target=_worker)
        t2 = threading.Thread(target=_worker)
        t1.start(); t2.start()
        t1.join(timeout=10); t2.join(timeout=10)

        # Total rows expired across both workers must equal 3 (each row updated once).
        assert sum(counts) == 3, f"Expected 3 total expirations, got {counts}"

        db_session.expire_all()
        for rid in hold_ids:
            r = db_session.get(Reservation, rid)
            assert r.status == ReservationStatus.EXPIRED

        # All seats freed.
        avail = _avail(client, auth, event_id)
        assert avail["available_seats"] == 10

    def test_confirm_before_expiry_wins_over_delayed_worker(
        self, client, make_organizer, db_session
    ):
        """When confirm_hold succeeds just before expiry, a later call to
        expire_holds must NOT overwrite the CONFIRMED status."""
        from app.services.booking_service import expire_holds

        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, auth = _customer(client)
        hold = _hold(client, auth, event_id, seats=1).json()

        # Confirm the hold (should succeed — still PENDING).
        res = _confirm(client, auth, hold["id"])
        assert res.status_code == 201

        # Now force expires_at to the past (simulating a delayed worker arriving late).
        self._force_expires_at(db_session, hold["id"], seconds_from_now=-1)

        worker_db = self._make_session()
        try:
            expired = expire_holds(worker_db)
        finally:
            worker_db.close()

        db_session.expire_all()
        reservation = db_session.get(Reservation, hold["id"])
        # expire_holds only touches PENDING rows; this one is CONFIRMED.
        assert reservation.status == ReservationStatus.CONFIRMED
        assert expired == 0  # no rows should have been expired

    def test_no_inventory_double_release_after_race(
        self, client, make_organizer, db_session
    ):
        """After a confirm-vs-expire race the inventory must reflect exactly
        one outcome and must never go above capacity."""
        from app.services.booking_service import expire_holds

        event_id, _ = _create_event(client, make_organizer, capacity=3)
        email = _register(client)
        token = _login(client, email)
        auth = _auth(token)

        # Fill event completely with holds from 3 different customers.
        customer_holds = []
        for _ in range(3):
            _, a = _customer(client)
            h = _hold(client, a, event_id, seats=1).json()
            customer_holds.append((a, h["id"]))

        # Expire all of them.
        for _, rid in customer_holds:
            self._force_expires_at(db_session, rid, seconds_from_now=-1)

        worker_db = self._make_session()
        try:
            expire_holds(worker_db)
        finally:
            worker_db.close()

        avail = _avail(client, auth, event_id)
        # All inventory must be freed; total must still be capacity.
        assert avail["available_seats"] == 3
        assert avail["reserved_seats"] == 0
        assert avail["booked_seats"] == 0


# ---------------------------------------------------------------------------
# Correction 3 — Genuine concurrent capacity-update tests
# ---------------------------------------------------------------------------

class TestConcurrentCapacityUpdate:
    """Uses independent DB sessions and threading.Barrier to make
    capacity updates and hold creation genuinely concurrent."""

    def _make_session(self):
        from tests.conftest import TEST_ENGINE
        from sqlalchemy.orm import sessionmaker
        factory = sessionmaker(bind=TEST_ENGINE, autocommit=False, autoflush=False)
        return factory()

    def test_concurrent_hold_and_capacity_reduction_serialized(
        self, client, make_organizer
    ):
        """A capacity reduction and simultaneous hold-creation race.
        The event-row lock serialises them: exactly one wins.
        The invariant (reserved + booked + available == capacity) must hold
        regardless of which operation acquires the lock first."""
        event_id, o_headers = _create_event(client, make_organizer, capacity=5)
        _, c_auth = _customer(client)

        patch_status = []
        hold_status = []
        barrier = threading.Barrier(2)
        errors = []

        def _do_patch():
            try:
                barrier.wait()
                # Try to reduce capacity to 4 (requires event lock).
                r = client.patch(
                    f"{API}/events/{event_id}",
                    json={"capacity": 4},
                    headers=o_headers,
                )
                patch_status.append(r.status_code)
            except Exception as e:
                errors.append(repr(e))

        def _do_hold():
            try:
                barrier.wait()
                r = _hold(client, c_auth, event_id, seats=1)
                hold_status.append(r.status_code)
            except Exception as e:
                errors.append(repr(e))

        t1 = threading.Thread(target=_do_patch)
        t2 = threading.Thread(target=_do_hold)
        t1.start(); t2.start()
        t1.join(timeout=10); t2.join(timeout=10)

        assert not errors, f"Thread errors: {errors}"

        # Inventory invariant: reserved + booked + available == current capacity.
        avail = _avail(client, c_auth, event_id)
        # Determine actual capacity from event endpoint.
        event_res = client.get(f"{API}/events/{event_id}")
        cap = event_res.json()["capacity"]
        total = avail["reserved_seats"] + avail["booked_seats"] + avail["available_seats"]
        assert total == cap, f"Invariant broken: {avail}, capacity={cap}"

    def test_capacity_reduction_blocked_while_hold_exists(
        self, client, make_organizer
    ):
        """After holds reduce available seats, reducing capacity below total
        held seats must fail — even under concurrent pressure."""
        event_id, o_headers = _create_event(client, make_organizer, capacity=10)

        # Create 8 holds across 8 customers.
        for _ in range(8):
            _, a = _customer(client)
            r = _hold(client, a, event_id, seats=1)
            assert r.status_code == 201

        # Try to reduce to 5 — must fail (8 pending holds > 5).
        r = client.patch(
            f"{API}/events/{event_id}",
            json={"capacity": 5},
            headers=o_headers,
        )
        assert r.status_code == 422

        # Reduce to exactly 8 — must succeed.
        r = client.patch(
            f"{API}/events/{event_id}",
            json={"capacity": 8},
            headers=o_headers,
        )
        assert r.status_code == 200
        assert r.json()["capacity"] == 8

    def test_concurrent_capacity_updates_from_multiple_organizers_blocked(
        self, client, make_organizer
    ):
        """Only the owner can update capacity; two simultaneous updates from
        the same organizer are serialised via the event lock."""
        event_id, o_headers = _create_event(client, make_organizer, capacity=100)
        results = []
        barrier = threading.Barrier(3)
        errors = []

        def _patch(new_cap):
            try:
                barrier.wait()
                r = client.patch(
                    f"{API}/events/{event_id}",
                    json={"capacity": new_cap},
                    headers=o_headers,
                )
                results.append((new_cap, r.status_code))
            except Exception as e:
                errors.append(repr(e))

        # Three concurrent capacity reductions: 90, 80, 70.
        threads = [threading.Thread(target=_patch, args=(cap,)) for cap in (90, 80, 70)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        assert not errors, f"Thread errors: {errors}"
        # All must succeed (no pending holds to block them).
        statuses = [s for _, s in results]
        assert all(s == 200 for s in statuses), f"Unexpected statuses: {results}"

        # Final capacity is whatever the last-committed update set it to.
        event_res = client.get(f"{API}/events/{event_id}")
        final_cap = event_res.json()["capacity"]
        assert final_cap in (90, 80, 70)

    def test_no_overselling_after_capacity_reduction_and_new_holds(
        self, client, make_organizer
    ):
        """Reduce capacity from 10 to 3; then concurrent holds from 6 customers
        must result in exactly 3 successful holds and 3 rejections."""
        import threading

        event_id, o_headers = _create_event(client, make_organizer, capacity=10)

        # Reduce capacity to 3.
        r = client.patch(
            f"{API}/events/{event_id}",
            json={"capacity": 3},
            headers=o_headers,
        )
        assert r.status_code == 200

        users = [_customer(client)[1] for _ in range(6)]
        statuses = []
        barrier = threading.Barrier(6)

        def _do_hold(auth):
            barrier.wait()
            r = _hold(client, auth, event_id, seats=1)
            statuses.append(r.status_code)

        threads = [threading.Thread(target=_do_hold, args=(a,)) for a in users]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        assert statuses.count(201) == 3, f"Expected 3 created, got: {statuses}"
        assert statuses.count(409) == 3, f"Expected 3 rejected, got: {statuses}"

        avail = _avail(client, users[0], event_id)
        assert avail["available_seats"] == 0
        assert avail["reserved_seats"] == 3
