# Testing & Quality Assurance

## Test Setup and Commands

### Backend (PostgreSQL + Pytest + Ruff)

Backend tests execute against a **real PostgreSQL database** (never SQLite) and apply all Alembic migrations (`alembic upgrade head` on setup, `alembic downgrade base` on teardown). The test harness refuses any `DATABASE_URL` whose database name does not end in `_test`.

```powershell
# PowerShell
$env:DATABASE_URL="postgresql+psycopg2://postgres:PASSWORD@localhost:5432/event_booking_test"
$env:TEST_ADMIN_DB_URL="postgresql://postgres:PASSWORD@localhost:5432/postgres"

python -m ruff check app tests scripts
python -m pytest -v
```

### Frontend (ESLint + TypeScript + Vitest + Vite Build)

```bash
cd frontend
npm run lint
npm run typecheck
npm test
npm run build
```

---

## Important Test Scenarios

### Authentication, Authorization, and Configuration (`tests/test_auth.py`, `tests/test_config.py`)
- Public registration always creates a `customer` account (`role` field in payload ignored); duplicate emails rejected with `409` at both service and DB unique constraint levels.
- Passwords hashed with bcrypt; password hashes never appear in API responses.
- Invalid credentials, deactivated accounts, malformed tokens, and expired JWTs rejected with `401`.
- Forged JWT `role` claims rejected (`403`) because authorization always reads the user's current role from PostgreSQL.
- `CORS_ORIGINS` parsing and preflight header allowance (`Authorization`, `Content-Type`, `X-Idempotency-Key`), and safe `500` responses without leaking internal details.

### Event Management & Migrations (`tests/test_events.py`, `tests/test_migrations.py`)
- Organizer-only creation (`201`), customer/anonymous rejection (`403`/`401`), positive capacity & `ends_at > starts_at` enforcement.
- Public event listing/details, authenticated single-snapshot availability calculation (`capacity - active_pending_holds - confirmed_bookings`).
- Capacity reduction blocked (`422`) when below confirmed bookings plus active pending holds; concurrent `PATCH` + `create_hold` serialized under `SELECT ... FOR UPDATE OF events`.
- Clean schema creation (`0001`–`0006`) and `upgrade head` / `downgrade base` / `-1` migration round-trips on an empty scratch database.

### Booking Engine & PostgreSQL Concurrency (`tests/test_bookings.py`, `tests/test_corrections.py`)
- **No overselling under contention:** `test_no_overselling_concurrent_holds` (8 threads, capacity 3) and `test_no_overselling_more_requests_than_capacity` (50 threads, capacity 5) using `threading.Barrier` and independent DB connections verify exact capacity admission (`201`) and `409` rejections with zero overselling.
- **Concurrent confirmations & cancellations:** `test_concurrent_confirmations_do_not_double_book` and `test_inventory_invariant_after_concurrent_operations` verify `reserved_seats + booked_seats + available_seats == capacity`.
- **Hold & confirmation idempotency:** Sequential and simultaneous barrier-synchronized duplicate hold requests (`test_simultaneous_duplicate_hold_requests`, `test_concurrent_duplicate_hold_requests_safe`) and duplicate confirmations (`test_simultaneous_duplicate_confirm`) create at most one record and consume inventory once; user-global key reuse with a different event or payload returns `409 Conflict` (`test_same_key_different_event_id_returns_409`, `test_concurrent_same_key_different_events_conflicts`).
- **Expiration boundary & worker races:** Inclusive boundary (`expires_at <= clock_timestamp()`) verified at `now()` (`test_confirmation_at_expiry_boundary_uses_db_clock`, `test_confirm_at_exact_expiry_boundary_returns_409`); barrier-synchronized `confirm_hold` vs `expire_holds` (`test_simultaneous_confirm_and_expire`, `test_simultaneous_confirm_and_expire_race`) and multi-worker races (`test_multiple_independent_expire_workers_idempotent`) serialize on the event row lock.
- **Ownership, `event_id` validation, and rollback:** Organizer accounts rejected with `403` on all booking endpoints; cross-customer access rejected with `403`; mismatched `/events/{event_id}/reservations/{rid}` returns `422`; failed holds leave no partial reservation or idempotency record (`test_failed_hold_leaves_no_partial_records`).

### Frontend Integration (`frontend/src/test/App.test.tsx`)
- Login failure handling and registration + auto-login workflow.
- Protected route redirection (`/my-bookings` -> `/login`) and role-based restriction (`/organizer/events/new` for customer).
- Organizer event creation and live availability rendering.
- Live seat availability shown on event listing cards (`EventsPage`) when signed in.
- Hold creation retry preserving the exact same `X-Idempotency-Key` across network errors, confirmation retry preserving its key across `500` errors, booking confirmation, and booking cancellation via native confirmation dialog.
- Live hold countdown expiration transitioning UI to expired state and `401` session expiration clearing auth state with user notice.

---

## Actual Verified Results (2026-12-08)

- **Backend Ruff Lint (`python -m ruff check app tests scripts`):** `All checks passed!`
- **Backend PostgreSQL Suite (`python -m pytest -v`):** **161 passed** (1 Starlette `httpx` deprecation warning; 0 failures, 0 skipped).
- **Frontend ESLint (`npm run lint`):** Passed (0 errors).
- **Frontend Typecheck (`npm run typecheck`):** Passed (0 errors).
- **Frontend Integration Tests (`npm test`):** **6 passed** (1 test file, 0 failures).
- **Frontend Production Build (`npm run build`):** Passed (`dist/index.html`, CSS, and JS bundles emitted).
- **Local End-to-End Smoke Verification:** Executed against live `uvicorn` (`127.0.0.1:8011`), built `vite preview` (`127.0.0.1:4173`), and PostgreSQL 16 (`event_booking_e2e_test`).

---

## CI Verification Status

- GitHub Actions workflow created at [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) covering `ruff`, `alembic upgrade head`, full `pytest` against a `postgres:16` service container, and frontend `lint` / `typecheck` / `test` / `build`.
- **Limitation:** Remote GitHub Actions execution has not been triggered or observed yet in this session because changes are verified locally prior to pushing to GitHub. All equivalent CI commands passed locally against PostgreSQL 16 and Node 22.

## Known Limitations

- Frontend integration tests use mocked `fetch` responses (`vi.fn()`) for deterministic UI state, timer, and network-failure simulation, complemented by the live `uvicorn` + `vite preview` + PostgreSQL smoke verification.
- Concurrency tests exercise multi-threaded HTTP/DB clients within a single test runner against local PostgreSQL 16 rather than multi-node distributed load testing.
