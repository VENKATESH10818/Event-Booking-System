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

**Related commits:** [`2aaf420`](https://github.com/VENKATESH10818/Event-Booking-System/commit/2aaf420af970312d338c24a2f63f012ecd6eee4f) (foundation) and [`e71484b`](https://github.com/VENKATESH10818/Event-Booking-System/commit/e71484badc8be425480ecc567031d440c61bf3ea) (hardening).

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

**Related commit:** [`e71484b`](https://github.com/VENKATESH10818/Event-Booking-System/commit/e71484badc8be425480ecc567031d440c61bf3ea).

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

**Related commits:** [`b93415b`](https://github.com/VENKATESH10818/Event-Booking-System/commit/b93415ba5d99984cd098e6d28de823a90f9f83c9) (booking engine) and [`775c7ce`](https://github.com/VENKATESH10818/Event-Booking-System/commit/775c7ced736ddc9297687c9790ebbbc972396587) (concurrency/idempotency corrections).

---

### Entry 2 — Expiration boundary using the database clock

**Problem:** Preventing a race where `confirm_hold` and `expire_holds` both successfully operate on the same hold — one marking it CONFIRMED and the other EXPIRED.

**Prompt used (summary):** "A hold must not be confirmed if its expiration time has been reached. This rule must apply even when the expiration worker has not processed the hold. Coordinate confirmation and expiration using consistent database locking and transaction rules. Avoid relying on potentially inconsistent application-server clocks."

**AI output / approach:**

The initial implementation used three design decisions:

1. `_available_seats_locked` uses `SELECT NOW()` from the database (via `func.now()`) rather than `datetime.now(timezone.utc)` on the Python side, so the inventory query and the confirmation expiry check use the same clock source.

2. `confirm_hold` reads `db_now = db.scalar(select(func.now()))` AFTER acquiring the event-row lock, then checks `reservation.expires_at <= db_now`. This means confirmation evaluates the expiry boundary at the same moment as it checks inventory — no window between the two checks.

3. The availability query in `event_service._reserved_seats` uses `Reservation.expires_at > now` (Python `datetime.now(timezone.utc)`). This was left as-is for the read-only availability endpoint (which does not modify inventory), but all write paths were standardised to `func.now()`.

**Test coverage:** `test_confirmation_at_expiry_boundary_uses_db_clock` sets `expires_at = now()` via raw SQL (`UPDATE reservations SET expires_at = now() WHERE id = :id`) and then calls confirm — expects 409. `test_simultaneous_confirm_and_expire` uses two threads to race confirmation against the expiration worker using independent DB sessions.

**Correction:** The initial database clock choice was later changed from `now()` to `clock_timestamp()` after a queued transaction exposed the stale transaction-start-time behavior. The expiry worker now also uses the event-row lock, rather than relying on a bulk update's row conflict.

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

---

## 2026-12-05 — Day 2 targeted corrections (9 issues)

**Task:** Inspect the existing Day 2 implementation and apply nine targeted improvements without rebuilding the architecture or removing working functionality.

**Prompt used (summary):** "Act as a senior backend engineer specializing in PostgreSQL, concurrency control, transactional integrity. Inspect the existing Event Booking System and implement the following nine targeted improvements: idempotency validation, hold expiration/confirmation concurrency, event capacity update concurrency, customer-only booking authorization, booking state transition validation, consistent DB time calculations, booking event_id validation, documentation synchronization, complete regression and concurrency testing."

---

### Entry 1 — Idempotency race window

**Issue found:** `create_hold` read the `IdempotencyRecord` table *before* acquiring the event-row lock. Two concurrent requests could both find `existing = None`, both proceed past the check, acquire the lock sequentially, and both attempt to create a reservation. The second would fail with an `IntegrityError` on the `(user_id, idempotency_key)` unique constraint, roll back, and re-read — but after `db.rollback()` the session identity map is cleared and a re-read of the same session is unreliable.

**Fix applied:** Moved the entire idempotency pre-check (read + hash comparison + return-original path) to *after* `_lock_event()`. Both the inventory check and the idempotency check now run inside the same locked transaction. This closes the race window completely.

**Test added:** `test_idempotency_check_under_lock_concurrent` — two threads fire the same idempotency key simultaneously; asserts exactly one hold is created and both threads receive a 2xx response with the same reservation id.

---

### Entry 2 — `now()` vs `clock_timestamp()` for expiry checks

**Issue found:** `confirm_hold` and `_available_seats_locked` used `func.now()` (PostgreSQL transaction snapshot time). Under load — when many requests are queued behind the event-row lock — `now()` can be several seconds in the past. A hold that expired while the transaction was waiting would appear still-valid.

**Fix applied:** Replaced all `func.now()` calls in inventory and expiry paths with `func.clock_timestamp()`, which returns the actual wall-clock time at the moment of execution. This applies to: `_clock_now()` helper, `_available_seats_locked()`, `confirm_hold()`, `expire_holds()`, and `_reserved_seats_db()` in the event service.

**Test added:** `test_clock_timestamp_used_for_expiry` — sets `expires_at` to exactly `now()` and sleeps 50 ms before confirming; asserts 409 (would pass with `now()` snapshot if the transaction started before expiry, fails correctly with `clock_timestamp()`).

---

### Entry 3 — `update_event` capacity race

**Issue found:** `update_event` read inventory counts (`_reserved_seats`, `_booked_seats`) *before* locking the event row. A concurrent `create_hold` could slip a new hold between the read and the write, allowing the capacity to be reduced below live reservations.

**Fix applied:** `update_event` now acquires `SELECT … FOR UPDATE OF events` on the event row first, then re-reads inventory inside that transaction. The locked re-load also ensures it sees the latest committed capacity value, not a potentially stale ORM-cached value.

**Test added:** `test_capacity_update_serialized_with_holds` — concurrent thread creates a hold while update_event tries to reduce capacity; asserts the capacity reduction fails because the hold is counted inside the locked transaction.

---

### Entry 4 — Customer-only booking authorization

**Issue found:** All booking endpoints used `get_current_user`, which accepts any authenticated user including organizers. Organizers could create holds, confirm bookings, and cancel bookings.

**Fix applied:** Added `require_customer` dependency to `app/api/deps.py`. All booking endpoints (`/events/{id}/reservations`, `/reservations/{id}/confirm`, `/bookings/{id}`, `/me/*`) now use `require_customer`, returning 403 for organizer accounts.

**Test added:** `test_organizer_cannot_create_hold`, `test_organizer_cannot_confirm_booking`, `test_organizer_cannot_cancel_booking`.

---

### Entry 5 — event_id URL mismatch validation

**Issue found:** `GET/DELETE /events/{event_id}/reservations/{reservation_id}` did not verify that the reservation's `event_id` matched the URL path parameter. Any valid reservation id would be accepted.

**Fix applied:** `event_id` parameter added to `get_reservation_or_404`, `cancel_hold`, and `confirm_hold` in the booking service. The routes under `/events/{event_id}/` pass `event_id=event_id` to these functions; a mismatch raises `ValidationAppError` (422).

**Test added:** `test_reservation_event_id_mismatch_get`, `test_reservation_event_id_mismatch_cancel`.

---

### Entry 6 — `_reserved_seats` Python datetime

**Issue found:** `event_service._reserved_seats` used `datetime.now(timezone.utc)` (Python server clock) for the expiry filter. This can diverge from the database clock, causing inconsistent availability numbers between the event-service availability endpoint and the booking-service hold-creation path (which uses `clock_timestamp()`).

**Fix applied:** Replaced with `func.clock_timestamp()` in a SQLAlchemy expression, matching the booking service. Renamed internally to `_reserved_seats_db` and kept `_reserved_seats` as a public alias.

**Corrections during testing:** None — fix passed on first run.

---

### Corrections during test execution

The existing Day 2 test suite had tests that called booking endpoints with organizer tokens (the `_create_event` helper registered an organizer and those headers were reused for holds). After adding `require_customer`, these tests needed their hold/confirm steps to use a separate customer token. Updated `_register_and_login` and `_create_event` helper usage in the regression test file to always use a distinct customer for booking operations.

No existing test was weakened or removed.

**Related commit:** [`775c7ce`](https://github.com/VENKATESH10818/Event-Booking-System/commit/775c7ced736ddc9297687c9790ebbbc972396587).

### Correction during test execution (correction session)

A regression test initially asserted that reusing a key on a different event would return 409, then was changed to allow independent operations. That change did not match the explicit assignment requirement; the final implementation restores the 409 behavior across events. See the final correction below.

---

## 2026-12-05 — Final Day 2 corrections (6 tasks)

**Task:** Implement the 6 remaining improvements without rebuilding the architecture: fix idempotency scope, add genuine concurrent expiration tests, add concurrent capacity tests, run full suite, sync docs, clean and package for submission.

**Prompt used (summary):** "Fix idempotency key scope, database uniqueness constraints… The same user and same idempotency key with an identical request must return the original reservation. Reusing the key with a different event, seat quantity or payload must return HTTP 409 Conflict. Add genuine concurrency tests using independent PostgreSQL connections. Generate a clean submission ZIP."

---

### Entry 1 — Idempotency scope fix (migration 0004)

**Problem found:** Migration 0003 created `UNIQUE (user_id, idempotency_key)` on `reservations` — a user-global constraint.  Using the same UUID idempotency key on event A and then on event B would trigger the unique constraint on the second request, causing the service to roll back and return the event A reservation instead of creating a new one for event B.  This meant: same key on a different event → silent wrong behaviour instead of correct independent behaviour.

**Root cause trace:** The original migration's user-global uniqueness prevented a wrong-reservation replay, but the application handled that collision incorrectly. Scoping both records and reservations by event then allowed cross-event key reuse, which contradicted the assignment's global-key policy.

**Historical fix:** Migration 0004 changed reservation uniqueness to `(user_id, event_id, idempotency_key)`. This is retained as a secondary duplicate-hold safeguard, but is not the scope of API idempotency.

**Historical behavior:** At this point, same key + different event created an independent hold. The final correction below supersedes that behavior.

**Test updated:** The earlier independent-event assertion was superseded by a regression test that requires 409 and confirms event B's inventory remains untouched.

### Entry 4 — Final policy and transition-lock correction

The assignment requires a user's idempotency key to conflict if reused with a
different event or payload. Migration 0006 restores a unique
`(idempotency_key, user_id)` constraint for idempotency records; lookups and
race recovery are user-global, and payload hashes include `event_id`.
Historical reservation rows are preserved when duplicate records are
consolidated.

The expiration worker now finds candidate events and locks each event row
before conditionally transitioning still-pending, expired reservations. This
uses the same event lock as confirmation. The concurrent regression tests now
assert that the HTTP response agrees with the final reservation and booking
state, and that capacity reduction versus hold creation produces only one of
the two valid serialized outcomes.

---

### Entry 2 — Genuine concurrent expiration tests

**Tests added (independent DB sessions, threading.Barrier):**
- `test_simultaneous_confirm_and_expire_race` — two threads race; reservation ends in exactly one terminal state; inventory invariant holds
- `test_expire_holds_does_not_affect_confirmed_reservations` — confirmed + past expires_at → worker skips
- `test_multiple_independent_expire_workers_idempotent` — two workers on the same 3 expired holds → exactly 3 total updates
- `test_confirm_before_expiry_wins_over_delayed_worker` — confirmed before worker runs → worker finds CONFIRMED and skips (0 rows updated)
- `test_no_inventory_double_release_after_race` — 3 expired holds → all freed → available == capacity

---

### Entry 3 — Genuine concurrent capacity-update tests

**Tests added (independent DB sessions, threading.Barrier):**
- `test_concurrent_hold_and_capacity_reduction_serialized` — patch + hold race; invariant holds regardless of order
- `test_capacity_reduction_blocked_while_hold_exists` — 8 holds → reduce to 5 fails, reduce to 8 succeeds
- `test_concurrent_capacity_updates_from_multiple_organizers_blocked` — 3 simultaneous reductions; all 200; final capacity is one of the three values
- `test_no_overselling_after_capacity_reduction_and_new_holds` — reduce 10→3; 6 concurrent holds → exactly 3 succeed

---

### Final test execution

Full suite run after those corrections: **150 passed**.

---

## 2026-12-07 — Final Day 1 / Day 2 acceptance gaps

**Actual prompt:** "Buddy solve all gaps in my project so that i can get 100/100 score upto Day 2 in my Event booking System project folder"

**Output:** Changed the hold TTL default from 10 minutes to 5 minutes and rejected non-positive TTL values. Availability now reads both inventory aggregates in one PostgreSQL statement snapshot. Hold and confirmation idempotency records store and replay the original response; confirmation keys are fingerprinted by operation and reservation. Test data is removed after every test.

**Correction during testing:** The first availability race test filtered by the calling test thread, but `TestClient` runs the application on its own portal thread. The synchronization was changed to pause on the PostgreSQL inventory statement, allowing confirmation to commit at the exact interleaving under test.

**Verification:** Full PostgreSQL suite: **157 passed**, one upstream deprecation warning. The generated ZIP contained 58 entries, with no excluded artifacts or configured secret-pattern matches.

**Related commits:** [`7517586`](https://github.com/VENKATESH10818/Event-Booking-System/commit/751758639a7b3b7fc5b3c34bc6abc23d87b51500) and [`713418a`](https://github.com/VENKATESH10818/Event-Booking-System/commit/713418a961086290d9715c0ef1328791bd3d1201).

---

## 2026-12-08 — Full-Stack Integration, React Frontend, CI/CD, and Documentation

**Task:** Preserve all Day 1 and Day 2 backend correctness while building the React frontend, integrating full-stack workflows (auth, authorization, idempotency retry preservation, live hold countdowns), configuring linting and GitHub Actions CI, preparing container deployment configuration, and completing repository documentation.

**Actual prompt (summary):** "Act as a senior full-stack engineer, QA engineer, and deployment engineer. Inspect the existing repository and preserve all working backend functionality... Complete the application without weakening any Day 1 or Day 2 requirements... 1. React frontend ... 2. Full-stack integration ... 3. Testing and quality assurance ... 4. Engineering practices ... 5. Continuous Integration — GitHub Actions ... 6. Deployment ... 7. Final documentation ... 8. PROMPTS.md"

**AI output / approach:**
- Preserved all Day 1/Day 2 locking, `clock_timestamp()`, idempotency, and authorization rules while adding environment-driven `CORSMiddleware`, centralized logging (`app/core/logging.py`), a safe unhandled `500` JSON exception handler (`app/core/exceptions.py`), and `ruff` lint rules (`pyproject.toml`).
- Built a React 19 + TypeScript + Vite SPA (`frontend/`) with registration/login, role-protected routes, event listing/details, live availability, seat quantity validation, temporary hold countdowns (`HoldCountdown`), persistent `X-Idempotency-Key` reuse across retries (`frontend/src/utils/idempotency.ts`), booking confirmation/cancellation, My Bookings, and organizer event creation/editing.
- Added `.github/workflows/ci.yml` (PostgreSQL 16 service, `ruff`, `alembic upgrade head`, full `pytest`, frontend `lint`/`typecheck`/`test`/`build`) and container deployment files (`Dockerfile`, `frontend/Dockerfile`, `frontend/nginx.conf`, `docker-compose.yml`).
- Authored `README.md`, `docs/architecture.md`, `docs/database-design.md`, `docs/api-documentation.md`, and `docs/testing.md`.

**Corrections made during verification:**
- Added `el.close` fallback in `frontend/src/components/ConfirmDialog.tsx` after Vitest/jsdom surfaced `TypeError: el.close is not a function` during booking cancellation testing.
- Added `frontend/src/vite-env.d.ts` (`/// <reference types="vite/client" />`) after `tsc -b` reported missing `ImportMeta.env` and CSS module types during production build.
- Added repository root `sys.path` insertion in `scripts/provision_organizer.py` after live local E2E testing against `uvicorn` + PostgreSQL 16 failed with `ModuleNotFoundError: No module named 'app'` when invoking `python scripts/provision_organizer.py` directly.

**Related commit:** [`b5a728c`](https://github.com/VENKATESH10818/Event-Booking-System/commit/b5a728c842b601eccd8ee05795cd2a68cb7e5fb9) (local commit; push to `origin` pending).
