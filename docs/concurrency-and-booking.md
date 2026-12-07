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

**Valid state transitions:**

| From | Via | To | Notes |
|---|---|---|---|
| PENDING | `confirm_hold` (before expiry) | CONFIRMED | Creates a Booking row |
| PENDING | `confirm_hold` (at/after expiry) | EXPIRED | No booking created |
| PENDING | `cancel_hold` | CANCELLED | Inventory released |
| PENDING | expiration worker | EXPIRED | Inventory excluded at query time immediately |
| CONFIRMED | `cancel_booking` | CANCELLED | Inventory released exactly once |
| CONFIRMED | `confirm_hold` (retry) | CONFIRMED | Idempotent — existing Booking returned |
| CANCELLED | `cancel_hold` (retry) | CANCELLED | Idempotent no-op |
| CANCELLED | `confirm_hold` | — | 409 Conflict |
| EXPIRED | `confirm_hold` | — | 409 Conflict |
| CANCELLED (Booking) | `cancel_booking` (retry) | CANCELLED | Idempotent no-op |

**Rules:**
- A PENDING hold that reaches `expires_at` is treated as expired in all inventory queries immediately — the expiration worker updating the status column is eventually consistent but availability is immediately correct.
- A CONFIRMED reservation cannot be directly cancelled; its linked Booking must be cancelled instead.
- Cancelling a Booking sets both `Booking.status = cancelled` and `Reservation.status = cancelled`.

---

## Inventory Rule

```
available_seats = capacity - active_pending_holds - confirmed_bookings
```

Where:
- **active_pending_holds** = `SUM(seats)` for `reservations WHERE status='pending' AND expires_at > clock_timestamp()`
- **confirmed_bookings** = `SUM(seats)` for `bookings WHERE status='confirmed'`

**Time source:** All inventory queries use `clock_timestamp()` — the PostgreSQL wall-clock function. This is consistent with how expiry boundaries are evaluated in `confirm_hold` and `expire_holds`. The Python-side `datetime.now()` is not used anywhere in inventory or expiry calculations.

A CONFIRMED reservation is counted through its Booking row (not as a hold), so it is never double-counted. Cancelled and expired items are excluded automatically by their status filters.

The availability endpoint calculates active holds and confirmed bookings in one SQL statement. This gives both aggregates the same PostgreSQL statement snapshot under `READ COMMITTED`, so a confirmation commit cannot be observed between the two counts.

---

## PostgreSQL Locking Strategy

Every inventory-changing operation follows the same three-step pattern inside a single database transaction:

1. **Lock the event row**
   ```sql
   SELECT … FROM events WHERE id = :id FOR UPDATE OF events
   ```
2. **Re-read inventory** inside the locked transaction (using `clock_timestamp()`)
3. **Write the state change** and commit

`FOR UPDATE OF events` restricts the lock to the events table only. The `Event` model has `lazy="joined"` on the organizer relationship, which produces a `LEFT OUTER JOIN users`. PostgreSQL forbids `FOR UPDATE` on the nullable side of an outer join, so `OF events` is required.

**Operations that hold the event lock:**

| Operation | Lock point |
|---|---|
| `create_hold` | Before idempotency check and inventory check |
| `confirm_hold` | Before re-reading reservation status and expiry check |
| `expire_holds` | Before updating holds for each affected event |
| `cancel_hold` | Before re-reading reservation status |
| `cancel_booking` | Before re-reading booking status |
| `update_event` (capacity change) | Before re-reading inventory counts |

**`expire_holds`** first finds event IDs with expired pending holds, in ascending order. For each event it acquires the same event-row lock used by `confirm_hold`, then conditionally updates only rows still pending and expired. The updates and confirmation therefore follow one lock order and cannot race to write different terminal states.

**What this guarantees:**
- Two concurrent `create_hold` calls for the same event queue at the event lock. The second sees the first's committed result.
- `confirm_hold` and `expire_holds` serialize on the event-row lock. The second operation re-checks reservation state after acquiring the lock, so the confirmation response and committed terminal state agree.
- `update_event` capacity checks see the same live inventory counts as `create_hold`.

**What this does NOT guarantee:**
- Inventory locks on **different events** do not block each other; requests reusing the same user/key still contend on the global idempotency constraint.
- The lock is released automatically on commit or rollback.

---

## Time Source: `clock_timestamp()` vs `now()`

PostgreSQL's `now()` returns the **transaction start time** (snapshot). If a transaction is queued behind an event-row lock for several seconds (e.g. during a 50-thread concurrency burst), `now()` will return the stale snapshot time, not the current wall-clock time.

`clock_timestamp()` returns the **actual wall-clock time** at the moment of execution, regardless of when the transaction started.

This system uses `clock_timestamp()` everywhere expiry is evaluated:
- `_available_seats_locked()` in the booking service
- `_reserved_seats_db()` in the event service
- `confirm_hold()` expiry boundary check
- `expire_holds()` worker condition

This ensures that a hold whose `expires_at` has passed is correctly treated as expired even when the confirming transaction spent time waiting in a lock queue.

---

## Fairness and Request-Ordering Policy

This system provides **best-effort ordering**, not strict FIFO.

When multiple transactions are blocked waiting for the same event-row lock, PostgreSQL releases it to one of the waiters in an order determined by the kernel scheduler. The actual admission order may differ from the request arrival order.

**Practical implication:** In a 10-user race for the last 3 seats, exactly 3 requests succeed (inventory correctness is guaranteed), but which 3 succeed is not deterministic across runs.

Strict FIFO would require an explicit queue table with per-request sequence numbers, which is out of scope.

---

## Idempotency

### Hold Creation

Supply `X-Idempotency-Key: <uuid>` on `POST /api/v1/events/{id}/reservations`.

| Scenario | Result |
|---|---|
| Same key, same event, same seats (retry) | Returns original hold — no extra inventory consumed |
| Same key, same event, different seats | `409 Conflict` |
| Same key, different event | `409 Conflict` |
| Concurrent reuse of the same key | A user/key unique constraint ensures at most one transaction commits; matching retries return the original hold and a different payload receives 409 |
| No key supplied | No idempotency guarantees — each request creates a new hold |

**Key scope (migration 0006):**
- **Idempotency records**: `UNIQUE (idempotency_key, user_id)` across request paths. `request_path` remains stored for context but does not scope key uniqueness.
- **Reservations** (`0004`): the additional `UNIQUE (user_id, event_id, idempotency_key)` constraint prevents duplicate holds for an event. API idempotency is user-global and checked against the idempotency record before creating a hold.

Thus a same-event identical retry returns the original reservation, while reuse for another event or payload conflicts.

**Implementation:** The idempotency pre-check happens **after acquiring the event-row lock** and looks up `(user_id, idempotency_key)` without filtering by request path. The first response body and status are stored in the same transaction as the reservation and replayed on matching retries. The global unique constraint also handles concurrent requests on different events, whose event locks do not conflict.

An `IdempotencyRecord` row is written inside the same transaction as the `Reservation` row. The record contains a `request_hash` (SHA-256 of `{seats, event_id}`). On retry, the record is found first under the event lock, the hash is verified, and the original `Reservation` is returned without touching inventory.

If concurrent requests on different events both pass the initial lookup, the user/key unique constraint allows only one transaction to commit. The losing transaction rolls back its reservation, re-reads the winner's record, and returns 409 when its payload hash differs.

### Booking Confirmation

Confirmation accepts the same `X-Idempotency-Key` header. Its fingerprint includes the operation and reservation ID, so a key cannot be reused for a different reservation or for hold creation. The original response is stored with the booking in the same transaction. Confirmation is also idempotent by virtue of the `UNIQUE` constraint on `bookings.reservation_id`. After acquiring the event lock and re-reading the reservation:
- If status is `CONFIRMED`, the existing `Booking` is returned.
- If status is `PENDING` and not expired, a new `Booking` is created.
- If the `Booking` INSERT races (concurrent duplicates), the `IntegrityError` handler re-reads and returns the winning booking.

### Key Scope and Retention

Idempotency keys are scoped by `(user_id, idempotency_key)` — a key used by user A does not conflict with the same string used by user B. Keys are retained indefinitely (no TTL or cleanup in this implementation).

---

## Hold Expiration

### Mechanism

The `BackgroundScheduler` (APScheduler, interval 60 s) finds distinct event
IDs with expired pending holds, locks each event in ascending ID order, and
then runs the following conditional update for that event:

```sql
UPDATE reservations
   SET status = 'expired'
 WHERE status = 'pending'
   AND event_id = :event_id
   AND expires_at <= clock_timestamp()
```

The worker commits all per-event transitions in one transaction. Each event
lock is the same lock used by confirmation and capacity-changing operations.

### Expiration Boundary

The boundary is inclusive: `expires_at <= clock_timestamp()` means the hold has expired.

This rule is applied consistently in three places:
1. **Availability query** (`_reserved_seats_db`): `expires_at > clock_timestamp()` — expired holds are excluded immediately.
2. **Confirmation** (`confirm_hold`): checks `expires_at <= clock_timestamp()` while holding the event lock.
3. **Worker** (`expire_holds`): same `<= clock_timestamp()` condition.

### Worker Recovery

If the application restarts, APScheduler restarts on the next startup and processes all past-due holds on its first tick (within 60 s). No in-memory state is lost.

### Race Between Confirmation and Expiration

Both `confirm_hold` and `expire_holds` lock the hold's event row before changing `status`:

- **Confirm wins:** Marks `CONFIRMED` and commits. The expiration worker subsequently re-checks and skips rows where `status != 'pending'`.
- **Expire wins:** Marks `EXPIRED` and commits. Confirmation subsequently re-reads the state and returns 409.

---

## Transaction Boundaries

| Operation | Lock acquired | Commits | Rolls back on |
|---|---|---|---|
| `create_hold` | `events.id FOR UPDATE OF events` | On success | Inactive event, insufficient inventory, idempotency race |
| `confirm_hold` | `events.id FOR UPDATE OF events` | On success | Expired/wrong-state hold, concurrent booking race |
| `cancel_hold` | `events.id FOR UPDATE OF events` | On success | Wrong state |
| `cancel_booking` | `events.id FOR UPDATE OF events` | On success | Wrong state |
| `update_event` | `events.id FOR UPDATE OF events` | On success | Capacity below inventory, invalid dates |
| `expire_holds` | Each affected `events.id FOR UPDATE OF events` | After all updates | On DB error |

The `get_db` dependency rolls back automatically on any unhandled exception.

---

## Authorization

**Booking operations are restricted to customer accounts.** All endpoints under `/events/{id}/reservations`, `/reservations/{id}/confirm`, `/bookings/{id}`, and `/me/*` use the `require_customer` dependency, which returns 403 if the authenticated user is an organizer.

Organizers use the event management API (`/events`) only.

Ownership of bookings and reservations is always verified from the JWT identity loaded from the database — never from request payload fields.

---

## event_id URL Validation

Endpoints nested under `/events/{event_id}/` validate that the reservation belongs to that event:
- `GET /events/{event_id}/reservations/{reservation_id}` — returns 422 if mismatch
- `DELETE /events/{event_id}/reservations/{reservation_id}` — returns 422 if mismatch

The `/reservations/{reservation_id}/confirm` endpoint is not nested under an event path, so no event_id check applies there.

---

## Known Limitations

| Limitation | Notes |
|---|---|
| Best-effort request ordering | No strict FIFO; documented above |
| No idempotency key TTL | Keys are retained indefinitely |
| Idempotency key scope | Scoped to `(user_id, idempotency_key)` — reuse for another event or payload returns 409 |
| Expiration worker interval | 60 s — `status` column updated within 60 s of expiry; availability is immediately correct |
| Single-row event lock | High-traffic events could become a bottleneck; partitioned locking not implemented |
| No payment integration | Booking confirmation is instantaneous with no payment step |
