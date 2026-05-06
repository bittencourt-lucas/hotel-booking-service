# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Python 3.12+ hotel booking API built with FastAPI, PostgreSQL, and Redis. Managed with Poetry. Three reservation types:

- **Individual/Family** — tiered room bookings (Lite / Regular / Deluxe)
- **Corporate** — min 3 rooms + conference room; volume discounts (5 / 10 / 15%)
- **Event** — corporate discounts for staff rooms + both showrooms; event fee negotiated offline by Sales

Payments are handled by an external Stripe microservice. Reservations follow an **Intent pattern**: created as a draft, updated with details, then confirmed (which triggers payment).

## Architecture — Modulith

This project uses a **Modulith**: a single deployable Python application organised into bounded modules. Keep it simple — no separate services, no message buses.

```
hotel_booking_service/
├── main.py               # FastAPI app, mounts all routers
├── config.py             # Settings via pydantic-settings (reads .env)
├── database.py           # SQLAlchemy async engine + session factory
├── auth/                 # Module: identity & access
│   ├── router.py         # POST /auth/register, /auth/login, GET /auth/oauth/*
│   ├── dependencies.py   # get_current_user FastAPI dependency
│   └── models.py         # User ORM model
├── reservations/         # Module: booking lifecycle
│   ├── router.py         # /reservations endpoints
│   ├── models.py         # ReservationIntent, RoomBooking, EventReservationDetails, Room
│   ├── schemas.py        # Pydantic request/response shapes
│   ├── service.py        # Business logic: discounts, status transitions, validation, inventory
│   └── enums.py          # ReservationType, ReservationStatus, BedroomTier
├── payments/             # Module: Stripe microservice client
│   ├── client.py         # Async HTTP client wrapping the Stripe microservice
│   └── schemas.py        # Pydantic models for Stripe request/response
└── migrations/           # Alembic migrations
```

**Module boundary rule**: modules may only import from each other's public surface (`router`, `schemas`, `service`). Never import from another module's `models.py` directly — go through its service layer.

## Commands

```bash
# Install dependencies (including dev)
poetry install

# Run the service
poetry run uvicorn hotel_booking_service.main:app --reload

# Run all tests
poetry run pytest

# Run a single test
poetry run pytest tests/path/to/test_file.py::test_function_name

# Run tests with coverage report
poetry run pytest --cov=hotel_booking_service --cov-report=term-missing

# Lint
poetry run flake8 .

# Run pre-commit hooks manually against all files
poetry run pre-commit run --all-files

# Generate a new Alembic migration
poetry run alembic revision --autogenerate -m "description"

# Apply migrations
poetry run alembic upgrade head
```

## Pre-commit Hooks

A `.pre-commit-config.yaml` must exist at the project root. It runs on every commit and enforces:

1. **flake8** — PEP 8 style and basic error detection
2. **pytest + coverage** — fails if coverage drops below 50%

Install hooks after cloning:
```bash
poetry run pre-commit install
```

The coverage gate runs `pytest --cov=hotel_booking_service --cov-fail-under=50`. PRs must not reduce coverage below this threshold.

## Testing Requirements

- Every **critical path** must have a test: reservation creation, status transitions, confirmation rules, discount calculations, Stripe client calls.
- Minimum **50% line coverage** enforced by pre-commit and CI.
- Use `pytest` with `pytest-asyncio` for async FastAPI routes.
- Mock the Stripe microservice client (`payments/client.py`) in unit tests — do not call the real service in tests.
- Integration tests that require a database should use a dedicated test database, not the production one.

## Reservation Intent Lifecycle

```
pending_details → ready → confirmed
       ↓              ↓
    cancelled      cancelled
```

- `pending_details`: created, missing required fields (rooms, event fee for Event type)
- `ready`: all required fields present; eligible for confirmation
- `confirmed`: `POST /reservations/{id}/confirm` called; Stripe PaymentIntent initiated
- `cancelled`: terminal; any non-confirmed intent may be cancelled

**Confirmation guards** (enforced in `reservations/service.py`):
- All types: ≥ 1 `RoomBooking`, status is `ready`
- All types: a `Room` of the required tier must be available for the booking dates (409 if none free); rooms are assigned to `RoomBooking.room_id` at confirm time using `SELECT … FOR UPDATE SKIP LOCKED`
- Corporate: ≥ 3 rooms
- Event: `event_room_fee_cents` is non-null

`cancel_reservation` nullifies all `room_id` values in the same transaction as the status change, releasing inventory atomically.

## Data Model Summary

| Model | Key fields |
|---|---|
| `ReservationIntent` | `id`, `type`, `status`, `guest_id`, `stripe_payment_intent_id`, `total_amount_cents` |
| `RoomBooking` | `reservation_id`, `room_id` (FK → `Room`, nullable until confirmed), `tier`, `guest_count`, `check_in`, `check_out`, `discounted_rate_cents` |
| `EventReservationDetails` | `reservation_id` (PK), `expected_attendees`, `event_room_fee_cents` (nullable — blocks confirmation) |
| `Room` | `id`, `tier`, `room_number` (unique) |

Amounts are always stored and transmitted in **cents** (smallest currency unit).

A DB-level exclusion constraint on `room_bookings` (`EXCLUDE USING gist (room_id WITH =, daterange(check_in, check_out) WITH &&) WHERE (room_id IS NOT NULL)`) makes double-booking impossible at the schema level.

`ReservationResponse` includes a `warnings: list[str]` field (empty by default). `PATCH /reservations/{id}` populates it when a newly added room's tier/dates have no inventory available, so callers get an early signal that confirmation may fail.

## Environment Variables

| Variable | Required | Description |
|---|---|---|
| `DATABASE_URL` | Yes | PostgreSQL connection string |
| `REDIS_URL` | Yes | Redis connection string |
| `SECRET_KEY` | Yes | JWT signing secret |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | Yes | Google OAuth credentials |
| `META_CLIENT_ID` / `META_CLIENT_SECRET` | Yes | Meta OAuth credentials |
| `STRIPE_SERVICE_URL` | Yes | Base URL of the Stripe microservice |
| `STRIPE_SERVICE_API_KEY` | Yes | Bearer token for the Stripe microservice |
| `ALLOWED_ORIGINS` | No | Comma-separated CORS origins; empty = blocked |

Copy `.env.example` to `.env` for local development.

## Stripe Microservice Contract

Key points when calling the external Stripe microservice:

- All write endpoints require `Authorization: Bearer <STRIPE_SERVICE_API_KEY>`
- Always pass `Idempotency-Key: <uuid-v4>` on `POST /payments`, `POST /customers`, `POST /refunds`
- Amounts in cents; currency as ISO 4217 lowercase (`"usd"`)
- Rate limits: 10 req/min on writes, 30 req/min on `GET /customers/{id}`
- Retry only on `429` and `503` with exponential backoff; never retry `400/401/402/404`
