# Database Design

All state—including user roles, seat availability, temporary holds, confirmed bookings, and idempotency outcomes—is persisted in PostgreSQL and managed through Alembic migrations (`alembic/versions/0001` through `0006`).

## Entity-Relationship Overview

```mermaid
erDiagram
    users ||--o{ events : "organizes (organizer_id)"
    users ||--o{ reservations : "places (user_id)"
    users ||--o{ bookings : "owns (user_id)"
    events ||--o{ reservations : "has holds"
    events ||--o{ bookings : "has bookings"
    reservations ||--o| bookings : "confirms into (reservation_id)"
    users ||--o{ idempotency_records : "scopes keys (user_id)"
```

## Tables and Relationships

| Table | Purpose | Key Columns | Relationships |
|---|---|---|---|
| `users` | Registered accounts | `id`, `email`, `full_name`, `hashed_password`, `role` (`user_role` enum: `customer`, `organizer`), `is_active` | One-to-many with `events` and `reservations` |
| `events` | Ticketed events with fixed capacity | `id`, `organizer_id`, `title`, `description`, `venue`, `starts_at`, `ends_at`, `capacity`, `is_active` | `organizer_id -> users.id` (`ON DELETE RESTRICT`) |
| `reservations` | Temporary seat holds | `id`, `user_id`, `event_id`, `seats`, `status` (`reservation_status` enum: `pending`, `confirmed`, `cancelled`, `expired`), `expires_at`, `idempotency_key` | `user_id -> users.id` (`CASCADE`), `event_id -> events.id` (`CASCADE`) |
| `bookings` | Confirmed seat allocations | `id`, `reservation_id`, `user_id`, `event_id`, `seats`, `status` (`confirmed`/`cancelled`), `booked_at` | `reservation_id -> reservations.id` (`RESTRICT`), `event_id -> events.id` (`RESTRICT`), `user_id -> users.id` (`CASCADE`) |
| `idempotency_records` | Saved responses for idempotent retries | `id`, `idempotency_key`, `user_id`, `request_path`, `request_hash`, `response_status`, `response_body` | Logical owner `user_id` |

All tables inherit `created_at` and `updated_at` (`TIMESTAMPTZ`, `server_default=now()`) from `TimestampMixin`.

## Constraints and Indexes

### Unique & Check Constraints
- `users`:
  - `uq_users_email` on `(email)`
- `events`:
  - `ck_events_capacity_positive`: `CHECK (capacity > 0)`
  - `ck_events_valid_dates`: `CHECK (starts_at IS NULL OR ends_at IS NULL OR ends_at > starts_at)` (added in migration `0002`)
- `reservations`:
  - `ck_reservations_seats_positive`: `CHECK (seats > 0)`
  - `uq_reservations_user_event_idempotency_key` on `(user_id, event_id, idempotency_key)` (migration `0004`, secondary per-event duplicate guard; PostgreSQL allows multiple `NULL` keys)
- `bookings`:
  - `uq_bookings_reservation` on `(reservation_id)` — guarantees at most one booking can ever be created from a reservation.
- `idempotency_records`:
  - `uq_idempotency_key_user` on `(idempotency_key, user_id)` (restored user-global uniqueness in migration `0006`).

### Indexes
- `users`: `ix_users_email` (`email`)
- `events`: `ix_events_organizer_id` (`organizer_id`), `ix_events_starts_at` (`starts_at`)
- `reservations`: `ix_reservations_user_id` (`user_id`), `ix_reservations_event_id` (`event_id`), `ix_reservations_expires_at` (`expires_at`), `ix_reservations_event_pending` (`event_id`, `status`)
- `bookings`: `ix_bookings_user_id` (`user_id`), `ix_bookings_event_id` (`event_id`)

## Inventory Representation

Inventory is never stored as a mutable `remaining_seats` counter that could drift. Instead, available seats are computed atomically from live rows:

```text
available_seats = capacity
                - SUM(reservations.seats WHERE status = 'pending' AND expires_at > clock_timestamp())
                - SUM(bookings.seats WHERE status = 'confirmed')
```

The availability read path computes both subqueries in a single SQL `SELECT` statement so both aggregates share one PostgreSQL statement snapshot under `READ COMMITTED`.

## Idempotency Record Design

- `idempotency_records` enforces uniqueness on `(idempotency_key, user_id)` across all endpoints and events (migration `0006`).
- `request_hash` stores a SHA-256 hex digest of canonical JSON:
  - Hold creation: `{"event_id": <int>, "seats": <int>}`
  - Hold confirmation: `{"operation": "confirm_hold", "reservation_id": <int>}`
- `response_status` and `response_body` store the serialized JSON outcome inside the **same database transaction** as the reservation or booking creation. Failed requests roll back cleanly and leave no partial `IdempotencyRecord`.
- Matching retries replay the stored response; reusing an existing key with a different payload, event, or operation fails hash verification with `409 Conflict`.
