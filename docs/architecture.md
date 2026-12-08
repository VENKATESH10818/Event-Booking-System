# System Architecture

## Main Components

The Event Booking System consists of four primary runtime components:

1. **React SPA Frontend (`frontend/`)**
   - Built with React 19, TypeScript, React Router, and Vite.
   - Provides public event browsing, authentication (`/login`, `/register`), customer booking workflows (`/events/:id`, `/my-bookings`), and organizer event creation/management (`/organizer/events/new`, event edit controls).
   - Manages client-side JWT session persistence, `401` session expiration recovery, live hold countdowns, and `X-Idempotency-Key` preservation across retries.

2. **FastAPI Application (`app/main.py`, `app/api/`)**
   - Exposes REST endpoints under `/api/v1` and `/health`.
   - Configures `CORSMiddleware`, centralized exception handlers (`{"error": {"code", "message", ...}}`), and structured application logging.
   - Enforces authentication and role checks (`get_current_user`, `require_customer`, `require_organizer`) by reading the user record and role from PostgreSQL on every authenticated request.

3. **Domain Services & Expiration Worker (`app/services/`, `app/core/scheduler.py`)**
   - `auth_service`: user registration (locked to `customer` role), bcrypt password verification, JWT issuance.
   - `event_service`: event creation, locked capacity/date updates, single-statement availability calculation.
   - `booking_service`: row-locked seat holds, confirmation into bookings, hold/booking cancellations, idempotency record verification/replay, and expired hold cleanup.
   - `scheduler`: APScheduler `BackgroundScheduler` polling every 60 seconds inside the API process to mark expired `pending` holds as `expired`.

4. **PostgreSQL Database (`alembic/`, `app/models/`)**
   - Source of truth for all user accounts, events, holds, bookings, and idempotency records.
   - Enforces capacity, date ordering, uniqueness, and row-level serialization (`SELECT ... FOR UPDATE OF events`).

## Architecture Diagram

```mermaid
flowchart LR
    Browser["React SPA (Vite / Nginx)"] -->|"HTTPS / JSON + JWT + X-Idempotency-Key"| API["FastAPI App (/api/v1)"]
    API --> Auth["auth_service"]
    API --> Events["event_service"]
    API --> Booking["booking_service"]
    Scheduler["APScheduler Worker (60s)"] -->|"Independent Session"| Booking
    Auth --> DB[("PostgreSQL 16")]
    Events --> DB
    Booking --> DB
```

## Backend and Frontend Interaction

- **Authentication:** Login returns a signed HS256 JWT (`access_token`) plus user metadata. The frontend attaches `Authorization: Bearer <token>` on protected calls and validates the session via `GET /api/v1/auth/me` on startup. Any `401` response clears local auth state and redirects to `/login`.
- **Authoritative Authorization:** Frontend route guards (`ProtectedRoute`) improve UX, while FastAPI dependencies (`require_customer`, `require_organizer`, and ownership checks in services) remain the authoritative enforcement boundary.
- **Inventory & Availability Consistency:** Frontend never decrements seat counts locally. After any hold creation, confirmation, hold/booking cancellation, hold countdown expiration, or `409 Conflict`, the UI re-fetches `GET /api/v1/events/{id}/availability` from the backend.
- **Idempotent Retries:** The frontend stores an operation-scoped UUID key in `sessionStorage` (`idem:hold:<userId>:<eventId>:<seats>` and `idem:confirm:<userId>:<reservationId>`) so network retries or duplicate clicks send the same `X-Idempotency-Key` until the operation completes or parameters change.
