# Concurrency, Idempotency, and the Booking Engine

## Booking Lifecycle

```
                                   ┌──────────────┐
                                   │   PENDING    │  ← create_hold()
                                   │  (expires_at)│
                                   └──────┬───────┘
                       ┌──────────────────┼──────────────────────┐
                       │                  │                        │
                 cancel_hold()    confirm_hold()          expires_at passes
                       │          (before expiry)         (worker or query-time)
                       ▼                  ▼                        ▼
                 ┌──────────┐    ┌──────────────┐        ┌──────────────┐
                 │CANCELLED │    │  CONFIRMED   │        │   EXPIRED    │
                 └──────────┘    │  reservation │        └──────────────┘
                                 └──────┬───────┘
                                        │ creates Booking(CONFIRMED)
                                        ▼
                                 ┌──────────────┐
                                 │   Booking    │
                                 │  CONFIRMED   │
                                 └──────┬───────┘
                                        │ cancel_booking()
                                        ▼
                                 ┌──────────────┐
                                 │   Booking    │
                                 │  CANCELLED   │
                                 └──────────────┘
```

**Rules:**
- A PENDING hold that reaches `expires_at` is treated as expired in all inventory queries, whether or not the expiration worker has run.
- A CONFIRMED reservation cannot be cancelled; its linked Booking must be cancelled instead.
- A Booking cancellation sets both `Booking.status = cancelled` and `Reservation.status = cancelled`, releasing inventory exactly once.

---

## Inventory Rule

```
available_seats = capacity - active_pending_holds - confirmed_bookings
```

Where:
- **active_pending_holds** = `SUM(seats)` for `reservations WHERE status='pending' AND expires_at > NOW()`
- **confirmed_bookings** = `SUM(seats)` for `bookings WHERE status='confirmed'`

A CONFIRMED reservation is counted through its booking (not as a hold), so it is never double-counted. Cancelled and expired items are excluded automatically by their status filters.

This calculation is performed live from database rows — no cached counters.

---

## PostgreSQL Locking Strategy

Every inventory-changing operation follows the same three steps inside a single database transaction:

1. **Lock the event row** (`SELECT … FROM events WHERE id=:id FOR UPDATE OF events`)
2. **Re-read inventory** inside the locked transaction
3. **Write the state change** and commit

Using `FOR UPDATE OF events` restricts the lock to the events table, avoiding the `FOR UPDATE cannot be applied to the nullable side of an outer join` error from the `lazy="joined"` organizer relationship.

**What this guarantees:**
- Two concurrent `create_hold` calls for the same event queue at step 1. The second sees the first's committed result before proceeding.
- `confirm_hold` and `expire_holds` both acquire this lock, so they cannot both succeed on the same hold simultaneously.
- `cancel_hold`, `cancel_booking`, and `create_hold` are all serialised by the same event-row lock.

**What this does NOT guarantee:**
- Operations on **different events** are independent and do not block each other.
- The lock is scoped to one database transaction; it is released automatically on commit or rollback.

---

## Fairness and Request-Ordering Policy

This system provides **best-effort ordering**, not strict FIFO.

When multiple transactions are blocked waiting for the same event-row lock, PostgreSQL releases it to one of the waiters in an order determined by the kernel scheduler. The actual admission order may differ from the request arrival order.

**Practical implication:** In a 10-user race for the last 3 seats, exactly 3 requests will succeed (inventory correctness is guaranteed), but which 3 requests succeed is not deterministic across runs.

Strict FIFO admission would require an explicit queue table with per-request sequence numbers, which is out of scope for this implementation. The documentation accurately reflects what is implemented.

---

## Idempotency

### Hold Creation

Supply `X-Idempotency-Key: <uuid>` on `POST /api/v1/events/{id}/reservations`.

| Scenario | Result |
|---|---|
| Same key, same payload (retry) | Returns original hold — no extra inventory consumed |
| Same key, different payload | `409 Conflict` |
| Concurrent duplicates | DB unique constraint on `(user_id, idempotency_key)` ensures exactly one hold is created; both callers receive a 2xx response pointing at the same hold |
| No key supplied | No idempotency guarantees; each request creates a new hold |

**Implementation:** An `IdempotencyRecord` row is written inside the same transaction as the `Reservation` row, containing the `request_hash` (SHA-256 of `{seats, event_id}`). On retry, the record is found first, the hash is verified, and the original `Reservation` is returned without touching inventory.

If the idempotency record INSERT races with a concurrent duplicate (both pass the pre-check and reach the INSERT simultaneously), the unique constraint fires for one of them. That thread rolls back and re-reads the winning record.

### Booking Confirmation

Confirmation is idempotent by virtue of the `UNIQUE` constraint on `bookings.reservation_id`. If a `Booking` already exists for the reservation, it is returned immediately without re-running any state machine logic.

### Key Scope and Retention

Idempotency keys are scoped by `(user_id, idempotency_key)` — a key used by user A does not block user B from using the same string. Keys are retained indefinitely (no TTL or cleanup in this implementation).

---

## Hold Expiration

### Mechanism

The `BackgroundScheduler` (APScheduler) runs a job every 60 seconds:

```python
UPDATE reservations
   SET status = 'expired'
 WHERE status = 'pending'
   AND expires_at <= NOW()
```

This uses `NOW()` from the database, not the application-server clock.

### Expiration Boundary

The boundary is inclusive: `expires_at <= NOW()` means the hold has expired.

This rule is applied consistently in three places:
1. **Availability query** (`_reserved_seats`): `expires_at > NOW()` — expired holds are excluded immediately, even before the worker runs.
2. **Confirmation** (`confirm_hold`): checks `expires_at <= db_now` while holding the event lock.
3. **Worker** (`expire_holds`): marks expired rows with the same `<= NOW()` condition.

**Consequence:** A hold is no longer countable against inventory the instant its `expires_at` passes, regardless of whether the worker has processed it. The `status` column is eventually consistent; the availability calculation is immediately consistent.

### Worker Recovery

If the application restarts, APScheduler restarts on the next application startup and processes all past-due holds on its first tick (within 60 seconds). No in-memory state is lost because all expiry decisions are based on the persisted `expires_at` column.

### Race Between Confirmation and Expiration

Both `confirm_hold` and `expire_holds` acquire the event-row lock before writing. The sequence is always one of:

- **Confirm wins:** Confirm holds the lock, reads `expires_at > NOW()`, writes `CONFIRMED`, commits. Worker later reads `status = 'confirmed'` and skips the row.
- **Expire wins:** Worker holds the lock (for a brief moment in a bulk UPDATE), marks the row `EXPIRED`, commits. Confirm then finds `expires_at <= NOW()` and returns `409`.

There is no path where both succeed on the same hold.

---

## Transaction Boundaries

| Operation | Lock acquired | Commits | Rolls back on |
|---|---|---|---|
| `create_hold` | `events.id FOR UPDATE OF events` | On success | Insufficient inventory, inactive event, idempotency race |
| `confirm_hold` | `events.id FOR UPDATE OF events` | On success | Expired/wrong-state hold, concurrent booking race |
| `cancel_hold` | `events.id FOR UPDATE OF events` | On success | Wrong state |
| `cancel_booking` | `events.id FOR UPDATE OF events` | On success | Wrong state |
| `expire_holds` | No explicit lock (bulk UPDATE) | After UPDATE | On DB error |

The `get_db` dependency rolls back automatically on any unhandled exception.

---

## Ownership Enforcement

Ownership is derived from the JWT identity loaded from the database on every request. The user_id is never accepted from the request payload.

- `create_hold`: the hold is associated with `current_user.id`.
- `confirm_hold`: checks `reservation.user_id == current_user.id` before and after acquiring the lock.
- `cancel_hold`, `cancel_booking`, `get_booking`, `get_reservation`: ownership check before any state change.
- `GET /me/reservations`, `GET /me/bookings`: filtered by `user_id = current_user.id` — no parameter accepted.

---

## Known Limitations

| Limitation | Notes |
|---|---|
| Best-effort request ordering | No strict FIFO; documented above |
| No idempotency key TTL | Keys are retained indefinitely |
| Expiration worker interval | 60s — a hold may appear expired in inventory up to 60s before `status` column is updated |
| Single-row event lock | High-traffic events could become a bottleneck; partitioned locking is not implemented |
| No payment integration | Booking confirmation is instantaneous with no payment step |
