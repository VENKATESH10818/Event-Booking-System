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
