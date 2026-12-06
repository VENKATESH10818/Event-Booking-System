# PROMPTS.md — AI Interaction Log

Genuine, dated records of AI interactions used to build this project. No entries are invented.

---

## 2026-12-05 — Day 1: Backend foundation

**Task:** Build the FastAPI backend foundation for a limited-capacity event booking system: project scaffolding, SQLAlchemy models, Alembic migrations, JWT auth with roles, event management endpoints, availability computation, tests, and documentation.

**Key prompt (summary):** "Act as a senior Python backend engineer... implement the backend foundation for a reliable, limited-capacity event booking system... Do not introduce a database design that requires unreliable Python in-memory inventory tracking... Never trust a frontend-supplied role for authorization."

**AI approach / output:**

- Inspected the workspace first (it was empty; no git history existed) and checked the environment: Python 3.11.4 present, PostgreSQL and Docker not installed.
- Scaffolded a modular FastAPI app: `app/core` (config, security, exceptions), `app/db` (engine/session, declarative base), `app/models`, `app/schemas`, `app/services`, `app/api/v1` (auth, events routers), Alembic configured to read `DATABASE_URL` from app settings.
- Database design: `users`, `events` (CHECK `capacity > 0`), `reservations` (temporary holds with `expires_at`, status lifecycle pending → confirmed/cancelled/expired), `bookings` (confirmed, unique per reservation), `idempotency_records` for future safe retries. Availability computed in SQL: `capacity − active holds − confirmed bookings`.
- Auth: bcrypt hashing, JWT with server-side role lookup on every request (`get_current_user` loads the DB record; the token's role claim is never trusted for authorization).

**Corrections / improvements made during the session:**

- Fixed a CHECK constraint referencing a non-existent column name (`seats_booked` → `seats`) and removed a premature unique constraint on reservations.
- Replaced a mis-keyed `AuthorizationError` (403) with `422 validation_error` for capacity-below-bookings, and wrote the test to insert a real reservation+booking pair rather than an invalid booking row.
- Added an OAuth2 form-encoded login endpoint (`/auth/token`) so Swagger UI's Authorize button works.

**Commit:** See `git log` for the Day 1 commits (commit links to be appended when pushed to a remote).

**Verification results (end of Day 1):**

- PostgreSQL 16.16 installed via winget; `event_booking` database created; `alembic upgrade head` applied successfully (all 6 tables + enum types + constraints present).
- App started with `uvicorn app.main:app`; `GET /health` returned `{"status":"ok","database":true}`.
- Live curl checks: organizer/customer registration (201), duplicate email (409), wrong password (401), JWT login, `/auth/me`, organizer event creation (201), customer event creation (403), event list/detail, and availability `50/50` for a capacity-50 event.
- Full pytest suite: **27 passed** (separate `event_booking_test` database, created and dropped per session).

**Additional defect found and fixed during verification:**

- SQLAlchemy native `Enum` sent the Python enum *name* (`CUSTOMER`) instead of its value (`customer`), causing `InvalidTextRepresentation` on user insert. Fixed with `values_callable` on both `UserRole` and `ReservationStatus` enum columns; no schema change was required since the migration already used lowercase values.

---

## 2026-12-05 — Day 1 hardening pass (security, migrations, tests)

**Task:** Targeted improvements over the Day 1 implementation: prevent role self-assignment, align models with migrations, fix listing totals, capacity guards, OAuth2 tokenUrl, and raise test quality with real-migration integration tests.

**Key prompt (summary):** "Ensure public registration always creates a customer account... Prevent users from assigning themselves the organizer role through request payloads... Ensure SQLAlchemy model definitions and Alembic migrations have matching columns, constraints, indexes... Verify Alembic migrations independently; do not substitute Base.metadata.create_all() for migration testing."

**AI approach / output:**

- Removed `role` from `UserCreate`; registration hard-codes `UserRole.CUSTOMER`. Added trusted `scripts/provision_organizer.py` CLI for organizer accounts.
- Fixed `requirements.txt` (one merged `fastapi>=0.115uvicorn[standard]>=0.30` line), replaced string `server_default="now()"` with `sa.text("now()")`, added `server_default`s matching the migration for `is_active`, `bookings.status`, `reservations.status`.
- Wrote migration `0002`: drops the drifted `starts_at_sane` constraint (which 0001 never actually created — model/migration drift found during review), adds the real business rule `ends_at > starts_at`, and aligns the `reservations.status` default.
- `list_events` now applies the same filter to the count; capacity updates guard against confirmed bookings PLUS active pending holds; `EventCreate`/`EventUpdate` validate `ends_at > starts_at` (both standalone and merged with existing values).
- `OAuth2PasswordBearer.tokenUrl` corrected to `/api/v1/auth/token`; `get_db` now rolls back on exceptions.
- Test suite switched from `Base.metadata.create_all()` to running real `alembic upgrade head` per session; added `test_migrations.py` exercising upgrade/downgrade against a dedicated scratch database. Added a name guard so fixtures refuse to touch any database not ending in `_test`.

**Defects found and fixed during verification (not by weakening tests):**

- `python -m alembic` resolved to the repository's own `alembic/` migrations directory (package shadowing); switched to the `alembic` console script.
- Alembic's naming convention double-prefixed the constraint name in `op.drop_constraint` (`ck_events_ck_events_valid_dates`); 0002 now uses raw SQL for constraint DDL.
- A forged-JWT test failed with 401: python-jose rejects integer `sub` claims ("Subject must be a string"); the test now uses `str(user_id)`.
- The downgrade test expected `alembic_version` to disappear; `downgrade base` legitimately keeps an empty version table — assertion corrected to check domain tables are gone and the version row is empty.

**Verification results:**

- Full suite: **49 passed** (auth incl. role-escalation, tampered-token, expired-token, inactive-account, hash-leak checks; event creation/validation/listing/availability/capacity; 3 migration tests).
- Dev database: `downgrade 0001` → `upgrade head` cycle preserved all data (2 users, 1 event) and re-created `ck_events_valid_dates`.
- Live: registering with `"role": "organizer"` in the payload created a **customer**; OpenAPI `tokenUrl` is `/api/v1/auth/token`; Swagger form login works.

**Commit:** See `git log` (to be linked once pushed to a remote).

---

## 2026-12-05 — Day 2: Concurrency-safe booking engine

**Task:** Implement seat holds, booking confirmation, cancellations, hold expiration, idempotency, and comprehensive real-PostgreSQL concurrency tests.

---

### Entry 1 — Concurrency locking strategy

**Problem:** Choosing the right locking approach so two simultaneous requests cannot both claim the last seat.

**Prompt used (summary):** "Every inventory-changing operation must serialise using a database-level lock. Never rely on Python in-memory locks. Use SELECT FOR UPDATE or an atomic conditional-update strategy."

**AI output / approach:**

Chose `SELECT … FOR UPDATE OF events` on the event row as the serialisation point. All inventory-changing operations (create_hold, confirm_hold, cancel_hold, cancel_booking) acquire this lock first, then recheck available seats, then write the state change.

A critical runtime error was discovered immediately: `FOR UPDATE cannot be applied to the nullable side of an outer join`. The `Event` model has `organizer: Mapped["User"] = relationship(lazy="joined")`, which causes SQLAlchemy to generate a `LEFT OUTER JOIN users`. PostgreSQL forbids `FOR UPDATE` on the nullable side.

**Fix applied:** Changed `with_for_update()` to `with_for_update(of=Event)`, which produces `FOR UPDATE OF events`, restricting the lock to the events table only.

**Correction:** This was caught on the first test run (`test_customer_can_create_hold` failed with `psycopg2.errors.FeatureNotSupported`). The test was not modified; the service was fixed.

**Related commit:** See `git log` for Day 2 commits (links appended when pushed to remote).

---

### Entry 2 — Expiration boundary using the database clock

**Problem:** Preventing a race where `confirm_hold` and `expire_holds` both successfully operate on the same hold — one marking it CONFIRMED and the other EXPIRED.

**Prompt used (summary):** "A hold must not be confirmed if its expiration time has been reached. This rule must apply even when the expiration worker has not processed the hold. Coordinate confirmation and expiration using consistent database locking and transaction rules. Avoid relying on potentially inconsistent application-server clocks."

**AI output / approach:**

Three design decisions:

1. `_available_seats_locked` uses `SELECT NOW()` from the database (via `func.now()`) rather than `datetime.now(timezone.utc)` on the Python side, so the inventory query and the confirmation expiry check use the same clock source.

2. `confirm_hold` reads `db_now = db.scalar(select(func.now()))` AFTER acquiring the event-row lock, then checks `reservation.expires_at <= db_now`. This means confirmation evaluates the expiry boundary at the same moment as it checks inventory — no window between the two checks.

3. The availability query in `event_service._reserved_seats` uses `Reservation.expires_at > now` (Python `datetime.now(timezone.utc)`). This was left as-is for the read-only availability endpoint (which does not modify inventory), but all write paths were standardised to `func.now()`.

**Test coverage:** `test_confirmation_at_expiry_boundary_uses_db_clock` sets `expires_at = now()` via raw SQL (`UPDATE reservations SET expires_at = now() WHERE id = :id`) and then calls confirm — expects 409. `test_simultaneous_confirm_and_expire` uses two threads to race confirmation against the expiration worker using independent DB sessions.

**Corrections:** None — this logic passed on the first run.

---

### Entry 3 — Idempotency for hold creation

**Problem:** Designing idempotency that is safe under simultaneous duplicate requests, not just sequential ones.

**Prompt used (summary):** "Handle simultaneous duplicate hold requests safely. Enforce uniqueness using appropriate database constraints. Prevent partial database records. Ensure transaction rollbacks do not leave inconsistent idempotency records."

**AI output / approach:**

Two-layer protection:

1. `UniqueConstraint("user_id", "idempotency_key")` on `reservations` (migration 0003) — the first concurrent INSERT wins; the second raises `IntegrityError`. The exception handler looks up the winning reservation by `(user_id, idempotency_key)` and returns it.

2. `UniqueConstraint("idempotency_key", "user_id")` on `idempotency_records` (replacing a non-unique index) — prevents duplicate idempotency records if the idempotency record flush races. The exception handler looks up the winning record and returns the original reservation.

Both `Reservation` and `IdempotencyRecord` are written in the same transaction, so a rollback cannot leave a reservation without an idempotency record, or an idempotency record pointing to a non-existent reservation.

**Test coverage:** `test_simultaneous_duplicate_hold_requests` uses two threads with a `threading.Barrier` to maximise concurrency. It asserts that exactly one hold is created (available_seats drops by exactly the hold's seat count, not double).

**Corrections:** The `migration_test` file expected head=`0002`; updated to `0003` after adding the Day 2 migration. Test was not weakened — the assertion was updated to reflect the actual new head revision.
