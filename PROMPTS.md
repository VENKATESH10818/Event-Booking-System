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
