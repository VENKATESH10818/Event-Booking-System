# API Documentation

Base prefix: `/api/v1` (interactive OpenAPI/Swagger UI available at `/docs`).

## Authentication & Authorization

- Pass `Authorization: Bearer <access_token>` for protected endpoints.
- Public registration (`POST /api/v1/auth/register`) always creates a `customer` account; any `role` field in the request body is ignored.
- Organizer accounts are provisioned out-of-band via `python scripts/provision_organizer.py <email>`.
- Server dependencies (`get_current_user`, `require_customer`, `require_organizer`) load the user's current role and `is_active` flag from PostgreSQL on every request.

---

## Endpoints Overview

| Method | Path | Auth | Description |
|---|---|---|---|
| `GET` | `/health` | Public | Liveness and PostgreSQL connectivity check |
| `POST` | `/api/v1/auth/register` | Public | Register a new customer account |
| `POST` | `/api/v1/auth/login` | Public | Login with JSON credentials (`email`, `password`) |
| `POST` | `/api/v1/auth/token` | Public | Login with OAuth2 form (`username`, `password`) |
| `GET` | `/api/v1/auth/me` | Authenticated | Get current authenticated user |
| `GET` | `/api/v1/events` | Public | List events (`?active_only=true\|false`) |
| `GET` | `/api/v1/events/{event_id}` | Public | Get event details |
| `GET` | `/api/v1/events/{event_id}/availability` | Authenticated | Live seat counts (`capacity`, `reserved_seats`, `booked_seats`, `available_seats`, `is_sold_out`) |
| `POST` | `/api/v1/events` | Organizer | Create an event |
| `PATCH` | `/api/v1/events/{event_id}` | Organizer (Owner) | Update event details, dates, capacity, or `is_active` |
| `POST` | `/api/v1/events/{event_id}/reservations` | Customer | Place a temporary seat hold (supports `X-Idempotency-Key`) |
| `GET` | `/api/v1/events/{event_id}/reservations/{reservation_id}` | Customer (Owner) | Get hold details (validates `event_id` match) |
| `DELETE` | `/api/v1/events/{event_id}/reservations/{reservation_id}` | Customer (Owner) | Cancel a pending hold |
| `POST` | `/api/v1/reservations/{reservation_id}/confirm` | Customer (Owner) | Confirm a pending hold into a booking (supports `X-Idempotency-Key`) |
| `GET` | `/api/v1/me/reservations` | Customer | List caller's holds |
| `GET` | `/api/v1/me/bookings` | Customer | List caller's bookings |
| `GET` | `/api/v1/bookings/{booking_id}` | Customer (Owner) | Get a booking |
| `DELETE` | `/api/v1/bookings/{booking_id}` | Customer (Owner) | Cancel a confirmed booking |

---

## Request and Response Examples

### Register Customer
`POST /api/v1/auth/register`

Request:
```json
{
  "email": "alice@example.com",
  "password": "StrongPassword123!",
  "full_name": "Alice Smith"
}
```
Response (`201 Created`):
```json
{
  "id": 1,
  "email": "alice@example.com",
  "full_name": "Alice Smith",
  "role": "customer",
  "is_active": true
}
```

### Login
`POST /api/v1/auth/login`

Request:
```json
{
  "email": "alice@example.com",
  "password": "StrongPassword123!"
}
```
Response (`200 OK`):
```json
{
  "access_token": "<jwt>",
  "token_type": "bearer",
  "expires_in": 3600,
  "user": {
    "id": 1,
    "email": "alice@example.com",
    "full_name": "Alice Smith",
    "role": "customer",
    "is_active": true
  }
}
```

### Create Event (Organizer)
`POST /api/v1/events`

Request:
```json
{
  "title": "Systems Engineering Summit",
  "description": "Concurrency and PostgreSQL internals.",
  "venue": "Main Auditorium",
  "starts_at": "2026-12-20T09:00:00Z",
  "ends_at": "2026-12-20T17:00:00Z",
  "capacity": 150,
  "is_active": true
}
```
Response (`201 Created`): returns `EventOut` with `id`, `organizer_id`, `capacity`, `created_at`, `updated_at`.

### Check Availability (Authenticated)
`GET /api/v1/events/1/availability`

Response (`200 OK`):
```json
{
  "event_id": 1,
  "capacity": 150,
  "reserved_seats": 4,
  "booked_seats": 10,
  "available_seats": 136,
  "is_sold_out": false
}
```

### Place Temporary Seat Hold (Customer)
`POST /api/v1/events/1/reservations`  
Headers: `Authorization: Bearer <jwt>`, `X-Idempotency-Key: <uuid>`

Request:
```json
{
  "seats": 2
}
```
Response (`201 Created`):
```json
{
  "id": 12,
  "event_id": 1,
  "seats": 2,
  "status": "pending",
  "expires_at": "2026-12-08T04:35:00.123456+00:00",
  "created_at": "2026-12-08T04:30:00.123456+00:00"
}
```

### Confirm Hold into Booking (Customer)
`POST /api/v1/reservations/12/confirm`  
Headers: `Authorization: Bearer <jwt>`, `X-Idempotency-Key: <uuid>`

Response (`201 Created`):
```json
{
  "id": 5,
  "reservation_id": 12,
  "event_id": 1,
  "seats": 2,
  "status": "confirmed",
  "booked_at": "2026-12-08T04:31:10.000000+00:00",
  "created_at": "2026-12-08T04:31:10.000000+00:00"
}
```

---

## HTTP Status Codes and Error Format

All errors use a consistent envelope:

```json
{
  "error": {
    "code": "conflict",
    "message": "Insufficient availability: 1 seat(s) remaining, 3 requested."
  }
}
```

Validation errors (`422`) also include field details:

```json
{
  "error": {
    "code": "validation_error",
    "message": "Request validation failed.",
    "details": [
      {
        "field": "seats",
        "message": "Input should be greater than 0"
      }
    ]
  }
}
```

| Status | `error.code` | Common Causes |
|---|---|---|
| `200` | — | Successful read, login, update, or cancellation |
| `201` | — | Resource created (register, create event, hold, confirm booking, or idempotent replay) |
| `401` | `authentication_failed` | Missing, expired, or invalid JWT; wrong login password; deactivated account |
| `403` | `forbidden` | Wrong role (e.g. organizer calling booking endpoint, customer creating event) or non-owner access |
| `404` | `not_found` | Event, reservation, or booking ID does not exist |
| `409` | `conflict` | Insufficient seats, duplicate email, expired/cancelled hold confirmation, or `X-Idempotency-Key` reused with a different payload/event |
| `422` | `validation_error` | Schema validation failure, `ends_at <= starts_at`, capacity reduced below booked+held seats, inactive event hold, or `event_id` mismatch on nested reservation route |
| `500` | `internal_error` | Unhandled server error (details logged server-side only; never exposed to client) |
