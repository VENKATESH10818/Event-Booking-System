# Event Booking System — Backend

A reliable, limited-capacity event booking backend built with FastAPI, PostgreSQL, and SQLAlchemy. Inventory is tracked entirely in the database (pending reservations + confirmed bookings), never in Python memory.

## Implemented Features (Day 1)

- User registration and login (bcrypt password hashing, JWT access tokens)
- `customer` and `organizer` roles with server-side authorization
- Organizer event creation with fixed capacity (validated, `capacity > 0`)
- Public event listing and detail retrieval
- Authenticated availability endpoint computed from reservations and bookings
- Capacity-change protection: capacity cannot drop below confirmed seats
- Centralized, consistent error responses (`{"error": {...}}`)
- Alembic migrations
- Pytest suite running against a separate PostgreSQL test database

## Implemented Features (Day 2)

- **Seat holds**: Customers create temporary holds with a configurable TTL (`RESERVATION_TTL_SECONDS`, default 5 min)
- **Concurrency-safe**: PostgreSQL row-level `SELECT … FOR UPDATE OF events` prevents overselling; event lock is acquired **before** inventory checks and idempotency checks
- **Hold confirmation**: Converts a pending hold to a confirmed booking atomically; uses `clock_timestamp()` for expiry boundary (not transaction snapshot `now()`)
- **Cancellation**: Hold and booking cancellation, releasing inventory exactly once
- **Idempotent holds**: Supply `X-Idempotency-Key`; the key is unique per customer across all events. Matching retries return the original hold; reuse with a different event or payload returns 409
- **Expiration worker**: APScheduler job marks expired holds using `clock_timestamp()` every 60 seconds; it locks each affected event before transitioning holds, matching confirmation's lock order
- **Customer-only booking**: All booking endpoints are restricted to `customer` accounts via `require_customer` dependency; organizers cannot create or manage bookings
- **event_id URL validation**: Reservation endpoints nested under `/events/{id}/` validate the reservation belongs to that event (422 on mismatch)
- **My bookings / reservations**: Customers retrieve their own holds and bookings; ownership enforced from the JWT identity
- **Consistent DB time**: `clock_timestamp()` used throughout — booking service, event service capacity checks, expiry worker — no Python `datetime.now()` in inventory calculations
- **Fairness policy**: Best-effort ordering via PostgreSQL row locking; no strict FIFO (see `docs/concurrency-and-booking.md`)

## Technology Stack

- Python 3.11, FastAPI, Pydantic v2
- PostgreSQL 16, SQLAlchemy 2.x (ORM), Alembic
- python-jose (JWT), passlib/bcrypt
- Pytest + httpx TestClient

## Prerequisites

- Python 3.11+
- PostgreSQL 14+ running locally

## Local Setup

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows
pip install -r requirements.txt -r requirements-dev.txt
copy .env.example .env            # then edit values
```

## Environment Variables

| Variable | Description | Example |
|---|---|---|
| `DATABASE_URL` | SQLAlchemy PostgreSQL URL; supply credentials through `.env` or the process environment | `postgresql+psycopg2://USER:PASSWORD@localhost:5432/event_booking` |
| `JWT_SECRET_KEY` | Secret for signing JWTs (generate with `secrets.token_hex(32)`) | random hex |
| `JWT_ALGORITHM` | JWT algorithm | `HS256` |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | Token lifetime | `60` |
| `RESERVATION_TTL_SECONDS` | How long a seat hold stays pending (must be positive) | `300` |
| `DEBUG` | Debug flag | `false` |

`DATABASE_URL` and `JWT_SECRET_KEY` are required settings and have no
hard-coded credential or signing-key defaults. Generate a new signing key
with `python -c "import secrets; print(secrets.token_hex(32))"` and set it in
your local `.env` or deployment secret manager. Rotating this key invalidates
existing access tokens; restart every application instance after updating it.
Never commit or distribute `.env`.

## Database Setup

Create the development database (adjust credentials as needed):

```sql
CREATE DATABASE event_booking;
```

## Migrations

```bash
alembic upgrade head        # apply all migrations
alembic revision --autogenerate -m "describe change"
alembic downgrade -1        # revert one migration
```

## Running the Application

```bash
uvicorn app.main:app --reload
```

- API base: `http://127.0.0.1:8000`
- Interactive docs (Swagger): `http://127.0.0.1:8000/docs`
- Health check (includes DB probe): `GET /health`

## Running Tests

Tests create and use a **separate test database**. Set `DATABASE_URL` to a
dedicated database whose name ends in `_test`, and set `TEST_ADMIN_DB_URL` to
the PostgreSQL admin connection URL. The session fixture applies real Alembic
migrations before running tests and refuses database names without the `_test`
suffix.

```bash
pytest                            # run all tests
pytest tests/test_bookings.py     # Day 2 booking engine tests only
pytest tests/test_migrations.py   # migration up/down verification
```

Requires PostgreSQL credentials supplied via `DATABASE_URL` and
`TEST_ADMIN_DB_URL`; no database credentials are hard-coded in the test suite.

Concurrency tests use real threads with independent database connections. They do not use mocks, SQLite, or artificial delays.

## Clean Submission Archive

Create a submission ZIP with local environment files, Git metadata, Python
caches, and test output files excluded:

```bash
python scripts/package_submission.py
```

The archive is written to `dist/event-booking-system-submission.zip`.

## Booking API Overview (Day 2)

| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/api/v1/events/{id}/reservations` | Customer JWT | Create a seat hold |
| GET | `/api/v1/events/{id}/reservations/{rid}` | Owner Customer JWT | Get a reservation (validates event_id match) |
| DELETE | `/api/v1/events/{id}/reservations/{rid}` | Owner Customer JWT | Cancel a hold (validates event_id match) |
| POST | `/api/v1/reservations/{rid}/confirm` | Owner Customer JWT | Confirm hold → booking |
| GET | `/api/v1/me/reservations` | Customer JWT | List my holds |
| GET | `/api/v1/me/bookings` | Customer JWT | List my bookings |
| GET | `/api/v1/bookings/{id}` | Owner Customer JWT | Get a booking |
| DELETE | `/api/v1/bookings/{id}` | Owner Customer JWT | Cancel a booking |

**Idempotency:** Send `X-Idempotency-Key: <uuid>` on hold creation or confirmation to make retries safe. Matching retries replay the saved response; reusing a user's key for a different operation or payload returns 409.

**Customer-only:** All booking endpoints return 403 for organizer accounts.

See [`docs/concurrency-and-booking.md`](docs/concurrency-and-booking.md) for locking strategy, `clock_timestamp()` time source, fairness policy, expiration boundary, idempotency, and inventory rules.

## API Overview

| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/api/v1/auth/register` | — | Create a **customer** account (role in payload is ignored) |
| POST | `/api/v1/auth/login` | — | Login, returns JWT (JSON body) |
| POST | `/api/v1/auth/token` | — | Login (OAuth2 form, for Swagger) |
| GET | `/api/v1/auth/me` | JWT | Current user |
| POST | `/api/v1/events` | Organizer | Create event |
| GET | `/api/v1/events` | — | List events |
| GET | `/api/v1/events/{id}` | — | Event details |
| GET | `/api/v1/events/{id}/availability` | JWT | Seat availability |
| PATCH | `/api/v1/events/{id}` | Organizer (owner) | Update event |

## Organizer Provisioning (trusted process)

Public registration always creates **customer** accounts; a `role` field in the
registration payload is ignored. To make an existing account an organizer, run
locally with database access:

```bash
python scripts/provision_organizer.py <email>
```

Authorization always reads the role from the database at request time, so a
stale or forged JWT role claim grants nothing.
