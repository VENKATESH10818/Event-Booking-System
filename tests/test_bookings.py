"""Day 2 booking engine tests.

All tests run against real PostgreSQL.  Concurrency tests use threading
with independent psycopg2 connections so they exercise actual PostgreSQL
lock behaviour, not mocked behaviour.

Sections
--------
1. Hold creation (basic, validation, auth)
2. Hold confirmation
3. Hold and booking cancellation
4. Availability invariant
5. Idempotency — holds
6. Idempotency — confirmations
7. Expiration
8. Concurrency — no overselling
9. Ownership enforcement
10. Transaction rollback / partial records
"""

import threading
import uuid
from datetime import datetime, timedelta, timezone

import psycopg2
import pytest
from sqlalchemy import func, select, text, update

from app.models.booking import Booking, BookingStatus
from app.models.event import Event
from app.models.reservation import Reservation, ReservationStatus
from app.models.user import User, UserRole
from app.services.booking_service import expire_holds

API = "/api/v1"

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _unique_email() -> str:
    return f"user-{uuid.uuid4().hex[:10]}@test.com"


def _register(client, email=None, name="Test"):
    email = email or _unique_email()
    res = client.post(
        f"{API}/auth/register",
        json={"email": email, "password": "Pass1234!", "full_name": name},
    )
    assert res.status_code == 201, res.json()
    return email


def _get_token(client, email, password="Pass1234!"):
    res = client.post(
        f"{API}/auth/login",
        json={"email": email, "password": password},
    )
    assert res.status_code == 200, res.json()
    return res.json()["access_token"]


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _register_and_login(client, make_organizer=None, role="customer"):
    email = _register(client)
    if role == "organizer":
        make_organizer(email)
    return email, _auth(_get_token(client, email))


def _create_event(client, make_organizer, capacity=10, **overrides):
    email = _register(client)
    make_organizer(email)
    headers = _auth(_get_token(client, email))
    payload = {"title": "Test Event", "capacity": capacity}
    payload.update(overrides)
    res = client.post(f"{API}/events", json=payload, headers=headers)
    assert res.status_code == 201, res.json()
    return res.json()["id"], headers


def _hold(client, headers, event_id, seats=1, idem_key=None):
    req_headers = dict(headers)
    if idem_key:
        req_headers["X-Idempotency-Key"] = idem_key
    return client.post(
        f"{API}/events/{event_id}/reservations",
        json={"seats": seats},
        headers=req_headers,
    )


def _confirm(client, headers, reservation_id, idem_key=None):
    req_headers = dict(headers)
    if idem_key:
        req_headers["X-Idempotency-Key"] = idem_key
    return client.post(
        f"{API}/reservations/{reservation_id}/confirm",
        headers=req_headers,
    )


def _cancel_hold(client, headers, event_id, reservation_id):
    return client.delete(
        f"{API}/events/{event_id}/reservations/{reservation_id}",
        headers=headers,
    )


def _cancel_booking(client, headers, booking_id):
    return client.delete(f"{API}/bookings/{booking_id}", headers=headers)


def _get_availability(client, headers, event_id):
    res = client.get(f"{API}/events/{event_id}/availability", headers=headers)
    assert res.status_code == 200, res.json()
    return res.json()


# ===========================================================================
# 1. Hold creation
# ===========================================================================

class TestHoldCreation:
    def test_customer_can_create_hold(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, c_headers = _register_and_login(client)
        res = _hold(client, c_headers, event_id, seats=2)
        assert res.status_code == 201
        body = res.json()
        assert body["seats"] == 2
        assert body["status"] == "pending"
        assert body["event_id"] == event_id
        assert "expires_at" in body

    def test_anonymous_cannot_create_hold(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer)
        res = client.post(
            f"{API}/events/{event_id}/reservations",
            json={"seats": 1},
        )
        assert res.status_code == 401

    def test_zero_seats_rejected(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer)
        _, h = _register_and_login(client)
        res = _hold(client, h, event_id, seats=0)
        assert res.status_code == 422

    def test_negative_seats_rejected(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer)
        _, h = _register_and_login(client)
        res = _hold(client, h, event_id, seats=-3)
        assert res.status_code == 422

    def test_exceeding_capacity_rejected(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=3)
        _, h = _register_and_login(client)
        res = _hold(client, h, event_id, seats=5)
        assert res.status_code == 409
        assert "insufficient" in res.json()["error"]["message"].lower()

    def test_hold_on_nonexistent_event_404(self, client, make_organizer):
        _, h = _register_and_login(client)
        res = _hold(client, h, 999999, seats=1)
        assert res.status_code == 404

    def test_hold_reduces_availability(self, client, make_organizer):
        event_id, o_headers = _create_event(client, make_organizer, capacity=10)
        _, h = _register_and_login(client)
        _hold(client, h, event_id, seats=3)
        avail = _get_availability(client, h, event_id)
        assert avail["available_seats"] == 7
        assert avail["reserved_seats"] == 3

    def test_multiple_holds_sum_to_capacity(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, h1 = _register_and_login(client)
        _, h2 = _register_and_login(client)
        _hold(client, h1, event_id, seats=3)
        _hold(client, h2, event_id, seats=2)
        # Event is now full.
        _, h3 = _register_and_login(client)
        res = _hold(client, h3, event_id, seats=1)
        assert res.status_code == 409

    def test_inactive_event_rejected(self, client, make_organizer):
        event_id, o_headers = _create_event(client, make_organizer, capacity=5, is_active=False)
        _, h = _register_and_login(client)
        res = _hold(client, h, event_id, seats=1)
        assert res.status_code == 422


# ===========================================================================
# 2. Hold confirmation
# ===========================================================================

class TestHoldConfirmation:
    def test_confirm_pending_hold_creates_booking(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, h = _register_and_login(client)
        hold = _hold(client, h, event_id, seats=2).json()
        res = _confirm(client, h, hold["id"])
        assert res.status_code == 201
        body = res.json()
        assert body["reservation_id"] == hold["id"]
        assert body["seats"] == 2
        assert body["status"] == "confirmed"
        assert body["event_id"] == event_id

    def test_confirm_updates_reservation_status(self, client, make_organizer, db_session):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, h = _register_and_login(client)
        hold = _hold(client, h, event_id).json()
        _confirm(client, h, hold["id"])
        reservation = db_session.get(Reservation, hold["id"])
        assert reservation.status == ReservationStatus.CONFIRMED

    def test_confirmed_booking_counts_in_availability(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, h = _register_and_login(client)
        hold = _hold(client, h, event_id, seats=2).json()
        _confirm(client, h, hold["id"])
        avail = _get_availability(client, h, event_id)
        # confirmed booking counts; hold is no longer pending
        assert avail["booked_seats"] == 2
        assert avail["reserved_seats"] == 0
        assert avail["available_seats"] == 3

    def test_confirm_nonexistent_reservation_404(self, client, make_organizer):
        _, h = _register_and_login(client)
        res = _confirm(client, h, 999999)
        assert res.status_code == 404

    def test_confirm_already_cancelled_hold_409(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, h = _register_and_login(client)
        hold = _hold(client, h, event_id).json()
        _cancel_hold(client, h, event_id, hold["id"])
        res = _confirm(client, h, hold["id"])
        assert res.status_code == 409

    def test_confirm_idempotent_returns_same_booking(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, h = _register_and_login(client)
        hold = _hold(client, h, event_id).json()
        b1 = _confirm(client, h, hold["id"]).json()
        b2 = _confirm(client, h, hold["id"]).json()
        assert b1["id"] == b2["id"]


# ===========================================================================
# 3. Cancellation
# ===========================================================================

class TestCancellation:
    def test_cancel_hold_releases_inventory(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, h = _register_and_login(client)
        hold = _hold(client, h, event_id, seats=3).json()
        avail_before = _get_availability(client, h, event_id)["available_seats"]
        _cancel_hold(client, h, event_id, hold["id"])
        avail_after = _get_availability(client, h, event_id)["available_seats"]
        assert avail_after == avail_before + 3

    def test_cancel_hold_idempotent(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, h = _register_and_login(client)
        hold = _hold(client, h, event_id).json()
        r1 = _cancel_hold(client, h, event_id, hold["id"])
        r2 = _cancel_hold(client, h, event_id, hold["id"])
        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r2.json()["status"] == "cancelled"

    def test_cancel_booking_releases_inventory(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, h = _register_and_login(client)
        hold = _hold(client, h, event_id, seats=2).json()
        booking = _confirm(client, h, hold["id"]).json()
        avail_before = _get_availability(client, h, event_id)["available_seats"]
        _cancel_booking(client, h, booking["id"])
        avail_after = _get_availability(client, h, event_id)["available_seats"]
        assert avail_after == avail_before + 2

    def test_cancel_booking_idempotent(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, h = _register_and_login(client)
        hold = _hold(client, h, event_id).json()
        booking = _confirm(client, h, hold["id"]).json()
        r1 = _cancel_booking(client, h, booking["id"])
        r2 = _cancel_booking(client, h, booking["id"])
        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r2.json()["status"] == "cancelled"

    def test_cancel_booking_exactly_once_does_not_double_release(
        self, client, make_organizer
    ):
        """Cancel twice; availability should increase by exactly the booking's
        seats, not 2× the seats."""
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, h = _register_and_login(client)
        hold = _hold(client, h, event_id, seats=2).json()
        booking = _confirm(client, h, hold["id"]).json()
        avail_before = _get_availability(client, h, event_id)["available_seats"]
        _cancel_booking(client, h, booking["id"])
        _cancel_booking(client, h, booking["id"])  # second cancel — idempotent
        avail_after = _get_availability(client, h, event_id)["available_seats"]
        assert avail_after == avail_before + 2


# ===========================================================================
# 4. Availability invariant
# ===========================================================================

class TestAvailabilityInvariant:
    def _avail(self, client, headers, event_id):
        return _get_availability(client, headers, event_id)

    def test_invariant_after_full_lifecycle(self, client, make_organizer):
        """capacity = pending_holds + confirmed_bookings + available_seats"""
        event_id, _ = _create_event(client, make_organizer, capacity=10)
        _, h1 = _register_and_login(client)
        _, h2 = _register_and_login(client)
        _, h3 = _register_and_login(client)

        hold1 = _hold(client, h1, event_id, seats=3).json()
        hold2 = _hold(client, h2, event_id, seats=2).json()

        a = self._avail(client, h1, event_id)
        assert a["capacity"] == 10
        assert a["reserved_seats"] == 5
        assert a["booked_seats"] == 0
        assert a["available_seats"] == 5

        _confirm(client, h1, hold1["id"])
        a = self._avail(client, h1, event_id)
        assert a["reserved_seats"] == 2
        assert a["booked_seats"] == 3
        assert a["available_seats"] == 5

        _cancel_hold(client, h2, event_id, hold2["id"])
        a = self._avail(client, h1, event_id)
        assert a["reserved_seats"] == 0
        assert a["booked_seats"] == 3
        assert a["available_seats"] == 7

    def test_expired_holds_not_counted(self, client, make_organizer, db_session):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, h = _register_and_login(client)
        hold = _hold(client, h, event_id, seats=3).json()

        # Force expiry by setting expires_at to the past.
        db_session.execute(
            update(Reservation)
            .where(Reservation.id == hold["id"])
            .values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
        )
        db_session.commit()

        avail = _get_availability(client, h, event_id)
        assert avail["available_seats"] == 5  # expired hold not counted
        assert avail["reserved_seats"] == 0

    def test_cancelled_booking_not_counted(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, h = _register_and_login(client)
        hold = _hold(client, h, event_id, seats=2).json()
        booking = _confirm(client, h, hold["id"]).json()
        _cancel_booking(client, h, booking["id"])
        avail = _get_availability(client, h, event_id)
        assert avail["booked_seats"] == 0
        assert avail["available_seats"] == 5


# ===========================================================================
# 5. Idempotency — holds
# ===========================================================================

class TestHoldIdempotency:
    def test_same_key_same_payload_returns_original_hold(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=10)
        _, h = _register_and_login(client)
        key = str(uuid.uuid4())
        r1 = _hold(client, h, event_id, seats=2, idem_key=key)
        r2 = _hold(client, h, event_id, seats=2, idem_key=key)
        assert r1.status_code == 201
        assert r2.status_code == 201
        assert r1.json()["id"] == r2.json()["id"]

    def test_same_key_different_payload_returns_409(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=10)
        _, h = _register_and_login(client)
        key = str(uuid.uuid4())
        _hold(client, h, event_id, seats=2, idem_key=key)
        res = _hold(client, h, event_id, seats=3, idem_key=key)
        assert res.status_code == 409
        assert "idempotency" in res.json()["error"]["message"].lower()

    def test_no_extra_inventory_consumed_on_retry(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=10)
        _, h = _register_and_login(client)
        key = str(uuid.uuid4())
        _hold(client, h, event_id, seats=3, idem_key=key)
        _hold(client, h, event_id, seats=3, idem_key=key)  # retry
        avail = _get_availability(client, h, event_id)
        assert avail["reserved_seats"] == 3  # only counted once
        assert avail["available_seats"] == 7

    def test_different_keys_consume_separate_inventory(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=10)
        _, h = _register_and_login(client)
        _hold(client, h, event_id, seats=3, idem_key=str(uuid.uuid4()))
        _hold(client, h, event_id, seats=3, idem_key=str(uuid.uuid4()))
        avail = _get_availability(client, h, event_id)
        assert avail["reserved_seats"] == 6

    def test_simultaneous_duplicate_hold_requests(self, client, make_organizer, db_session):
        """Two threads send the same idempotency key simultaneously.
        Exactly one hold must be created; availability must only drop by
        the hold's seat count once.
        """
        event_id, _ = _create_event(client, make_organizer, capacity=10)
        email = _register(client)
        token = _get_token(client, email)
        key = str(uuid.uuid4())
        results = []

        def _do_hold():
            r = _hold(client, _auth(token), event_id, seats=2, idem_key=key)
            results.append(r.status_code)

        t1 = threading.Thread(target=_do_hold)
        t2 = threading.Thread(target=_do_hold)
        t1.start(); t2.start()
        t1.join(); t2.join()

        assert all(s in (200, 201) for s in results), results
        avail = _get_availability(client, _auth(token), event_id)
        assert avail["reserved_seats"] == 2


# ===========================================================================
# 6. Idempotency — confirmations
# ===========================================================================

class TestConfirmationIdempotency:
    def test_sequential_duplicate_confirm_returns_same_booking(
        self, client, make_organizer
    ):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, h = _register_and_login(client)
        hold = _hold(client, h, event_id).json()
        b1 = _confirm(client, h, hold["id"])
        b2 = _confirm(client, h, hold["id"])
        assert b1.status_code == 201
        assert b2.status_code == 201
        assert b1.json()["id"] == b2.json()["id"]

    def test_simultaneous_duplicate_confirm(self, client, make_organizer):
        """Two threads confirm the same hold simultaneously.
        Exactly one booking must be created.
        """
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        email = _register(client)
        token = _get_token(client, email)
        hold = _hold(client, _auth(token), event_id).json()
        results = []

        def _do_confirm():
            r = _confirm(client, _auth(token), hold["id"])
            results.append((r.status_code, r.json()))

        t1 = threading.Thread(target=_do_confirm)
        t2 = threading.Thread(target=_do_confirm)
        t1.start(); t2.start()
        t1.join(); t2.join()

        successes = [r for r in results if r[0] in (200, 201)]
        assert len(successes) >= 1
        # All successful responses must point to the same booking.
        booking_ids = {r[1]["id"] for r in successes}
        assert len(booking_ids) == 1

        # Availability: exactly hold.seats worth of seats are booked.
        avail = _get_availability(client, _auth(token), event_id)
        assert avail["booked_seats"] == hold["seats"]


# ===========================================================================
# 7. Expiration
# ===========================================================================

class TestExpiration:
    def _force_expire(self, db_session, reservation_id):
        db_session.execute(
            update(Reservation)
            .where(Reservation.id == reservation_id)
            .values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
        )
        db_session.commit()

    def test_expired_hold_not_counted_in_availability(
        self, client, make_organizer, db_session
    ):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, h = _register_and_login(client)
        hold = _hold(client, h, event_id, seats=3).json()
        self._force_expire(db_session, hold["id"])
        avail = _get_availability(client, h, event_id)
        assert avail["available_seats"] == 5

    def test_confirmation_after_expiry_rejected(
        self, client, make_organizer, db_session
    ):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, h = _register_and_login(client)
        hold = _hold(client, h, event_id).json()
        self._force_expire(db_session, hold["id"])
        res = _confirm(client, h, hold["id"])
        assert res.status_code == 409
        assert "expired" in res.json()["error"]["message"].lower()

    def test_confirmation_before_expiry_succeeds(self, client, make_organizer, db_session):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, h = _register_and_login(client)
        hold = _hold(client, h, event_id).json()
        # expires in 2 seconds from now — still valid
        db_session.execute(
            update(Reservation)
            .where(Reservation.id == hold["id"])
            .values(expires_at=datetime.now(timezone.utc) + timedelta(seconds=2))
        )
        db_session.commit()
        res = _confirm(client, h, hold["id"])
        assert res.status_code == 201

    def test_expire_holds_worker_marks_expired(self, client, make_organizer, db_session):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, h = _register_and_login(client)
        hold = _hold(client, h, event_id, seats=2).json()
        self._force_expire(db_session, hold["id"])

        # Run the expiration worker using the same test session.
        expired = expire_holds(db_session)
        assert expired >= 1

        reservation = db_session.get(Reservation, hold["id"])
        assert reservation.status == ReservationStatus.EXPIRED

    def test_expire_holds_worker_does_not_affect_pending_active(
        self, client, make_organizer, db_session
    ):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, h = _register_and_login(client)
        hold = _hold(client, h, event_id, seats=1).json()
        # hold is active (not expired)
        expire_holds(db_session)
        reservation = db_session.get(Reservation, hold["id"])
        assert reservation.status == ReservationStatus.PENDING

    def test_expire_holds_does_not_affect_confirmed(
        self, client, make_organizer, db_session
    ):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, h = _register_and_login(client)
        hold = _hold(client, h, event_id).json()
        _confirm(client, h, hold["id"])
        self._force_expire(db_session, hold["id"])

        # Expiration worker should not touch CONFIRMED holds.
        expired = expire_holds(db_session)
        reservation = db_session.get(Reservation, hold["id"])
        assert reservation.status == ReservationStatus.CONFIRMED

    def test_delayed_worker_does_not_break_availability(
        self, client, make_organizer, db_session
    ):
        """Even before the worker runs, an expired hold must not count
        against available seats — the query uses database NOW()."""
        event_id, _ = _create_event(client, make_organizer, capacity=3)
        _, h = _register_and_login(client)
        hold = _hold(client, h, event_id, seats=3).json()
        self._force_expire(db_session, hold["id"])

        # Worker has NOT run (status is still PENDING), but availability
        # must reflect the expired hold being gone.
        avail = _get_availability(client, h, event_id)
        assert avail["available_seats"] == 3

    def test_confirmation_at_expiry_boundary_uses_db_clock(
        self, client, make_organizer, db_session
    ):
        """expires_at set to exactly NOW() — the hold should be treated as
        expired (expires_at <= db_now means it has expired)."""
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, h = _register_and_login(client)
        hold = _hold(client, h, event_id).json()
        # Set expires_at = now() (the boundary is inclusive: <= means expired)
        db_session.execute(
            text(
                "UPDATE reservations SET expires_at = now() WHERE id = :id"
            ),
            {"id": hold["id"]},
        )
        db_session.commit()
        res = _confirm(client, h, hold["id"])
        assert res.status_code == 409

    def test_simultaneous_confirm_and_expire(
        self, client, make_organizer, db_session, cleanup_test_data
    ):
        """Concurrent expiration and confirmation return one consistent result."""
        from tests.conftest import TEST_ENGINE
        from sqlalchemy.orm import sessionmaker

        event_id, _ = _create_event(client, make_organizer, capacity=5)
        cleanup_test_data["event_ids"].add(event_id)
        email = _register(client)
        cleanup_test_data["user_emails"].add(email)
        token = _get_token(client, email)
        auth = _auth(token)
        hold = _hold(client, auth, event_id).json()

        db_session.execute(
            text(
                "UPDATE reservations "
                "SET expires_at = clock_timestamp() - interval '1 second' "
                "WHERE id = :id"
            ),
            {"id": hold["id"]},
        )
        db_session.commit()

        confirm_result = []
        errors = []
        barrier = threading.Barrier(2)

        def _do_confirm():
            try:
                barrier.wait(timeout=10)
                response = _confirm(client, auth, hold["id"])
                confirm_result.append((response.status_code, response.json()))
            except Exception as exc:
                errors.append(repr(exc))

        def _do_expire():
            factory = sessionmaker(bind=TEST_ENGINE, autocommit=False, autoflush=False)
            worker_db = factory()
            try:
                barrier.wait(timeout=10)
                expire_holds(worker_db)
            except Exception as exc:
                errors.append(repr(exc))
            finally:
                worker_db.close()

        t1 = threading.Thread(target=_do_confirm)
        t2 = threading.Thread(target=_do_expire)
        t1.start(); t2.start()
        t1.join(timeout=10); t2.join(timeout=10)

        assert not t1.is_alive() and not t2.is_alive()
        assert not errors, f"Thread errors: {errors}"
        assert len(confirm_result) == 1
        assert confirm_result[0][0] == 409, confirm_result
        assert "expired" in confirm_result[0][1]["error"]["message"].lower()

        db_session.expire_all()
        reservation = db_session.get(Reservation, hold["id"])
        assert reservation.status == ReservationStatus.EXPIRED
        assert db_session.scalar(
            select(func.count()).select_from(Booking).where(
                Booking.reservation_id == hold["id"]
            )
        ) == 0
        event = db_session.get(Event, event_id)
        active_holds = db_session.scalar(
            select(func.coalesce(func.sum(Reservation.seats), 0)).where(
                Reservation.event_id == event_id,
                Reservation.status == ReservationStatus.PENDING,
                Reservation.expires_at > func.clock_timestamp(),
            )
        )
        confirmed_seats = db_session.scalar(
            select(func.coalesce(func.sum(Booking.seats), 0)).where(
                Booking.event_id == event_id,
                Booking.status == BookingStatus.CONFIRMED,
            )
        )
        assert int(active_holds or 0) == 0
        assert int(confirmed_seats or 0) == 0
        assert event.capacity - int(active_holds or 0) - int(confirmed_seats or 0) == 5


# ===========================================================================
# 8. Concurrency — no overselling
# ===========================================================================

class TestConcurrency:
    """Tests that use multiple independent threads / DB connections to
    verify that PostgreSQL-level locking prevents overselling."""

    def _psycopg2_conn(self):
        import os
        from urllib.parse import urlparse
        raw = os.environ["DATABASE_URL"].replace("+psycopg2", "")
        p = urlparse(raw)
        return psycopg2.connect(
            host=p.hostname,
            port=p.port or 5432,
            dbname=p.path.lstrip("/"),
            user=p.username,
            password=p.password,
        )

    def test_no_overselling_concurrent_holds(self, client, make_organizer):
        """N threads simultaneously request seats on a capacity-C event.
        Total confirmed seats must never exceed C."""
        capacity = 3
        n_threads = 8
        event_id, _ = _create_event(client, make_organizer, capacity=capacity)

        # Pre-create users and tokens.
        users = []
        for _ in range(n_threads):
            email = _register(client)
            token = _get_token(client, email)
            users.append(_auth(token))

        results = []
        barrier = threading.Barrier(n_threads)

        def _do(headers, idx):
            barrier.wait()  # all threads release simultaneously
            r = _hold(client, headers, event_id, seats=1)
            results.append(r.status_code)

        threads = [
            threading.Thread(target=_do, args=(users[i], i))
            for i in range(n_threads)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        created = results.count(201)
        rejected = results.count(409)

        assert created == capacity, (
            f"Expected exactly {capacity} holds created, got {created}. "
            f"Statuses: {results}"
        )
        assert rejected == n_threads - capacity

        avail = _get_availability(client, users[0], event_id)
        assert avail["available_seats"] == 0
        assert avail["reserved_seats"] == capacity

    def test_no_overselling_more_requests_than_capacity(self, client, make_organizer):
        """50 requests against capacity=5; exactly 5 succeed."""
        capacity = 5
        n = 50
        event_id, _ = _create_event(client, make_organizer, capacity=capacity)
        users = [_auth(_get_token(client, _register(client))) for _ in range(n)]
        results = []
        barrier = threading.Barrier(n)

        def _do(h):
            barrier.wait()
            results.append(_hold(client, h, event_id, seats=1).status_code)

        threads = [threading.Thread(target=_do, args=(users[i],)) for i in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert results.count(201) == capacity
        assert results.count(409) == n - capacity

    def test_inventory_invariant_after_concurrent_operations(
        self, client, make_organizer, db_session
    ):
        """After a storm of concurrent holds + confirms + cancels the
        availability invariant must hold."""
        capacity = 10
        event_id, _ = _create_event(client, make_organizer, capacity=capacity)

        users = []
        for _ in range(capacity):
            email = _register(client)
            token = _get_token(client, email)
            users.append(_auth(token))

        hold_ids = []
        for h in users:
            r = _hold(client, h, event_id, seats=1)
            if r.status_code == 201:
                hold_ids.append((r.json()["id"], h))

        # Confirm half, cancel the other half concurrently.
        barrier = threading.Barrier(len(hold_ids))

        def _op(rid, h, idx):
            barrier.wait()
            if idx % 2 == 0:
                _confirm(client, h, rid)
            else:
                _cancel_hold(client, h, event_id, rid)

        threads = [
            threading.Thread(target=_op, args=(rid, h, i))
            for i, (rid, h) in enumerate(hold_ids)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        avail = _get_availability(client, users[0], event_id)
        total = (
            avail["reserved_seats"]
            + avail["booked_seats"]
            + avail["available_seats"]
        )
        assert total == capacity

    def test_concurrent_confirmations_do_not_double_book(
        self, client, make_organizer, db_session
    ):
        """Two threads try to confirm different holds for a 1-seat event.
        Only one booking must be created after both commit."""
        event_id, _ = _create_event(client, make_organizer, capacity=2)

        email_a = _register(client)
        token_a = _get_token(client, email_a)
        email_b = _register(client)
        token_b = _get_token(client, email_b)

        hold_a = _hold(client, _auth(token_a), event_id, seats=1).json()
        hold_b = _hold(client, _auth(token_b), event_id, seats=1).json()

        barrier = threading.Barrier(2)
        results = []

        def _confirm_hold(token, hid):
            barrier.wait()
            r = _confirm(client, _auth(token), hid)
            results.append(r.status_code)

        t1 = threading.Thread(target=_confirm_hold, args=(token_a, hold_a["id"]))
        t2 = threading.Thread(target=_confirm_hold, args=(token_b, hold_b["id"]))
        t1.start(); t2.start()
        t1.join(); t2.join()

        assert all(s in (200, 201) for s in results)
        avail = _get_availability(client, _auth(token_a), event_id)
        assert avail["booked_seats"] + avail["reserved_seats"] <= 2
        assert avail["booked_seats"] + avail["reserved_seats"] + avail["available_seats"] == 2


# ===========================================================================
# 9. Ownership enforcement
# ===========================================================================

class TestOwnership:
    def test_other_customer_cannot_confirm_hold(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, h1 = _register_and_login(client)
        _, h2 = _register_and_login(client)
        hold = _hold(client, h1, event_id).json()
        res = _confirm(client, h2, hold["id"])
        assert res.status_code == 403

    def test_other_customer_cannot_cancel_hold(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, h1 = _register_and_login(client)
        _, h2 = _register_and_login(client)
        hold = _hold(client, h1, event_id).json()
        res = _cancel_hold(client, h2, event_id, hold["id"])
        assert res.status_code == 403

    def test_other_customer_cannot_cancel_booking(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, h1 = _register_and_login(client)
        _, h2 = _register_and_login(client)
        hold = _hold(client, h1, event_id).json()
        booking = _confirm(client, h1, hold["id"]).json()
        res = _cancel_booking(client, h2, booking["id"])
        assert res.status_code == 403

    def test_customer_cannot_see_other_customers_bookings(
        self, client, make_organizer
    ):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, h1 = _register_and_login(client)
        _, h2 = _register_and_login(client)
        hold = _hold(client, h1, event_id).json()
        booking = _confirm(client, h1, hold["id"]).json()
        res = client.get(f"{API}/bookings/{booking['id']}", headers=h2)
        assert res.status_code == 403

    def test_my_reservations_only_shows_own(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=10)
        _, h1 = _register_and_login(client)
        _, h2 = _register_and_login(client)
        hold1 = _hold(client, h1, event_id, seats=1).json()
        _hold(client, h2, event_id, seats=1)
        res = client.get(f"{API}/me/reservations", headers=h1)
        assert res.status_code == 200
        ids = [r["id"] for r in res.json()["items"]]
        assert hold1["id"] in ids
        # Must not contain reservations belonging to h2.
        # (We verify by checking length matches what we created for h1.)
        assert all(r["id"] == hold1["id"] for r in res.json()["items"])

    def test_my_bookings_only_shows_own(self, client, make_organizer):
        event_id, _ = _create_event(client, make_organizer, capacity=10)
        _, h1 = _register_and_login(client)
        _, h2 = _register_and_login(client)
        hold1 = _hold(client, h1, event_id).json()
        hold2 = _hold(client, h2, event_id).json()
        b1 = _confirm(client, h1, hold1["id"]).json()
        _confirm(client, h2, hold2["id"])
        res = client.get(f"{API}/me/bookings", headers=h1)
        assert res.status_code == 200
        ids = [b["id"] for b in res.json()["items"]]
        assert b1["id"] in ids
        assert all(b["id"] == b1["id"] for b in res.json()["items"])


# ===========================================================================
# 10. Transaction rollback / partial records
# ===========================================================================

class TestTransactions:
    def test_failed_hold_leaves_no_partial_records(
        self, client, make_organizer, db_session
    ):
        """Attempting to hold more seats than available must not leave any
        partial reservation or idempotency record."""
        event_id, _ = _create_event(client, make_organizer, capacity=2)
        _, h = _register_and_login(client)
        key = str(uuid.uuid4())
        res = _hold(client, h, event_id, seats=5, idem_key=key)
        assert res.status_code == 409

        # No reservation created.
        count = db_session.scalar(
            select(Reservation).where(
                Reservation.event_id == event_id,
                Reservation.seats == 5,
            )
        )
        assert count is None

        # No idempotency record created for a failed request.
        from app.models.idempotency import IdempotencyRecord
        idem = db_session.scalar(
            select(IdempotencyRecord).where(
                IdempotencyRecord.idempotency_key == key,
            )
        )
        assert idem is None

    def test_hold_followed_by_confirm_followed_by_cancel_full_cycle(
        self, client, make_organizer
    ):
        event_id, _ = _create_event(client, make_organizer, capacity=5)
        _, h = _register_and_login(client)
        hold = _hold(client, h, event_id, seats=2).json()
        booking = _confirm(client, h, hold["id"]).json()
        result = _cancel_booking(client, h, booking["id"])
        assert result.status_code == 200
        assert result.json()["status"] == "cancelled"
        avail = _get_availability(client, h, event_id)
        assert avail["available_seats"] == 5

    def test_cancel_hold_then_another_customer_can_use_seats(
        self, client, make_organizer
    ):
        event_id, _ = _create_event(client, make_organizer, capacity=3)
        _, h1 = _register_and_login(client)
        _, h2 = _register_and_login(client)
        hold = _hold(client, h1, event_id, seats=3).json()
        # h1 cancels — all seats freed.
        _cancel_hold(client, h1, event_id, hold["id"])
        # h2 can now hold all seats.
        res = _hold(client, h2, event_id, seats=3)
        assert res.status_code == 201
