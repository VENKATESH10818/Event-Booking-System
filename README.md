# Event Booking System

A full-stack, concurrency-safe limited-capacity event booking application built with **FastAPI**, **PostgreSQL**, **SQLAlchemy**, **Alembic**, and **React + TypeScript (Vite)**.

All seat inventory is tracked transactionally in PostgreSQL (`capacity - active_pending_holds - confirmed_bookings`) using row-level locking (`SELECT ... FOR UPDATE OF events`) and database wall-clock time (`clock_timestamp()`).

## Key Features

- **Authentication & Role-Based Authorization**:
  - Public registration creates `customer` accounts (`role` fields in payloads are ignored).
  - Organizer accounts are provisioned via trusted CLI (`scripts/provision_organizer.py`).
  - HS256 JWT authentication; server-side dependencies always read the user's current role and active status from PostgreSQL.
- **Event Management**:
  - Organizers can create events (`capacity > 0`, `ends_at > starts_at`), toggle active status, and update capacity (protected against dropping below confirmed bookings + active holds).
  - Public event listing and event detail pages; authenticated live seat availability (`available_seats`, `reserved_seats`, `booked_seats`, `is_sold_out`).
- **Concurrency-Safe Booking Engine**:
  - Temporary seat holds with configurable TTL (`RESERVATION_TTL_SECONDS`, default `300` seconds).
  - `SELECT ... FOR UPDATE OF events` serializes concurrent holds, confirmations, cancellations, capacity updates, and background expiration per event.
  - Inclusive expiration boundary (`expires_at <= clock_timestamp()`), enforced identically in availability reads, confirmation, and the 60-second APScheduler expiration worker.
  - User-global `X-Idempotency-Key` support (`UNIQUE (idempotency_key, user_id)`) with SHA-256 payload fingerprinting (`409 Conflict` on mismatched reuse).
- **React Frontend (`frontend/`)**:
  - Responsive, accessible UI for event browsing, customer registration/login, seat quantity selection, live hold countdowns, booking confirmation/cancellation, My Bookings, and organizer event creation/management.
  - Preserves `X-Idempotency-Key` across retries of the same logical operation, handles `401` session expiration cleanly, and refreshes availability from the backend after inventory-changing operations.

## Technology Stack

- **Backend:** Python 3.11, FastAPI, Pydantic v2, SQLAlchemy 2.x, Alembic, psycopg2-binary, APScheduler, python-jose, passlib/bcrypt
- **Database:** PostgreSQL 16
- **Frontend:** React 19, TypeScript, React Router, Vite
- **Quality & Testing:** Pytest, httpx TestClient, Ruff, Vitest, React Testing Library, ESLint, GitHub Actions

## Architecture Overview

See [`docs/architecture.md`](docs/architecture.md) for component responsibilities and data flow, [`docs/database-design.md`](docs/database-design.md) for schema/constraints/indexes, [`docs/api-documentation.md`](docs/api-documentation.md) for endpoint contracts, and [`docs/concurrency-and-booking.md`](docs/concurrency-and-booking.md) for locking, idempotency, fairness, and expiration semantics.

## Prerequisites

- Python 3.11+
- PostgreSQL 14+ (16 recommended)
- Node.js 20+ (22 recommended) and npm

## Local Setup

### 1. Backend Setup

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows (or: source .venv/bin/activate on Linux/macOS)
pip install -r requirements.txt -r requirements-dev.txt
copy .env.example .env            # then edit DATABASE_URL and JWT_SECRET_KEY
```

### 2. Environment Variables

#### Backend (`.env`)

| Variable | Description | Example |
|---|---|---|
| `DATABASE_URL` | SQLAlchemy PostgreSQL connection URL | `postgresql+psycopg2://USER:PASSWORD@localhost:5432/event_booking` |
| `JWT_SECRET_KEY` | HS256 signing secret (`python -c "import secrets; print(secrets.token_hex(32))"`) | 64-char hex string |
| `JWT_ALGORITHM` | JWT signing algorithm | `HS256` |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | Access token lifetime in minutes | `60` |
| `RESERVATION_TTL_SECONDS` | Temporary hold lifetime in seconds (must be `> 0`) | `300` |
| `CORS_ORIGINS` | Allowed frontend origins (comma-separated or JSON array) | `http://localhost:5173,http://127.0.0.1:5173` |
| `LOG_LEVEL` | Python logging level | `INFO` |
| `DEBUG` | Debug flag | `false` |

#### Frontend (`frontend/.env`)

| Variable | Description | Example |
|---|---|---|
| `VITE_API_BASE_URL` | Backend base URL (no trailing slash) | `http://127.0.0.1:8000` |

### 3. Database Setup and Migrations

Create the PostgreSQL database and apply Alembic migrations:

```sql
CREATE DATABASE event_booking;
```

```bash
alembic upgrade head
```

To create an organizer account after registering via the UI or `/api/v1/auth/register`:

```bash
python scripts/provision_organizer.py organizer@example.com
```

### 4. Running Backend and Frontend

Start the FastAPI backend:

```bash
uvicorn app.main:app --reload
```

Start the React frontend in another terminal:

```bash
cd frontend
copy .env.example .env
npm install
npm run dev
```

- Frontend UI: `http://localhost:5173`
- Backend API: `http://127.0.0.1:8000`
- Swagger / OpenAPI docs: `http://127.0.0.1:8000/docs`
- Health check: `GET http://127.0.0.1:8000/health`

## Testing & Code Quality

See [`docs/testing.md`](docs/testing.md) for detailed scenarios, real PostgreSQL concurrency evidence, and latest results.

### Backend Lint & PostgreSQL Test Suite

Tests require a dedicated PostgreSQL test database whose name ends in `_test`:

```powershell
# PowerShell example
$env:DATABASE_URL="postgresql+psycopg2://postgres:PASSWORD@localhost:5432/event_booking_test"
$env:TEST_ADMIN_DB_URL="postgresql://postgres:PASSWORD@localhost:5432/postgres"
ruff check app tests scripts
pytest -v
```

### Frontend Lint, Typecheck, Tests & Build

```bash
cd frontend
npm run lint
npm run typecheck
npm test
npm run build
```

## Continuous Integration (GitHub Actions)

The workflow at [`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs on `push` and `pull_request` to `main` and `master`:

- **Backend job:** Provisions a `postgres:16` service container with health checks, runs `ruff check app tests scripts`, verifies `alembic upgrade head`, and runs the complete `pytest` suite (including real PostgreSQL concurrency, idempotency, expiration, and migration tests).
- **Frontend job:** Installs dependencies with `npm ci`, runs `npm run lint`, `npm run typecheck`, `npm test`, and builds the production bundle (`npm run build`).

## Deployment

Production containerization and Render Blueprint files are included:

- [`render.yaml`](render.yaml): One-click Render Blueprint provisioning a managed PostgreSQL database, FastAPI web service (`alembic upgrade head && uvicorn ...`), and static React SPA with rewrite routing (`DATABASE_URL` automatically normalizes `postgres://` and `postgresql://` schemes to `postgresql+psycopg2://`).
- [`Dockerfile`](Dockerfile): FastAPI backend image that runs `alembic upgrade head` on startup before launching `uvicorn`.
- [`frontend/Dockerfile`](frontend/Dockerfile) & [`frontend/nginx.conf`](frontend/nginx.conf): Multi-stage Vite build served by Nginx with SPA fallback routing and optional `/api/` reverse proxy.
- [`docker-compose.yml`](docker-compose.yml): Full-stack deployment with persistent PostgreSQL storage (`postgres_data` volume), backend, and frontend.

Run the containerized production stack locally (requires Docker Desktop / Engine running):

```bash
docker compose up --build
```

Deploy publicly on Render:

1. Push your repository to GitHub (keep it private until submission deadline).
2. In Render Dashboard, choose **New + -> Blueprint** and select the repository (`render.yaml`).
3. Update `CORS_ORIGINS` on `event-booking-api` and `VITE_API_BASE_URL` on `event-booking-web` to match your generated `.onrender.com` URLs if custom service names differ.
4. Register an account in the deployed UI and promote it to organizer from the Render Shell:
   ```bash
   python scripts/provision_organizer.py organizer@example.com
   ```

> **Note on External Cloud Deployment:** External cloud hosting credentials/CLIs (Render, Railway, Fly.io, Vercel, GCP, etc.) are not present in this local environment, so no live public cloud URL has been provisioned or verified from this machine. See [`docs/testing.md`](docs/testing.md) for local verification results.

## Clean Submission Archive

```bash
python scripts/package_submission.py
```

Generates `dist/event-booking-system-submission.zip` with secrets, `.git`, `node_modules`, caches, and temporary logs excluded.

## Known Limitations

- **Fairness policy:** Best-effort ordering via PostgreSQL row locks rather than strict FIFO queuing (documented in [`docs/concurrency-and-booking.md`](docs/concurrency-and-booking.md)).
- **Idempotency retention:** `idempotency_records` rows are retained indefinitely with no TTL purge job.
- **No payment gateway:** Booking confirmation transitions directly without external payment processing.
- **Public cloud deployment:** Container/Docker Compose deployment artifacts are provided, but live external cloud deployment could not be executed without cloud credentials.
