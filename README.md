# Hotel Booking Service

A Python 3.12+ REST API for hotel reservations. Built with FastAPI, PostgreSQL, Redis, and SQLAlchemy. Payments are delegated to an external Stripe microservice.

---

## Reservation Types

### Individual / Family
Standard room bookings. Three bedroom tiers:

| Tier | Beds | Max Guests |
|---|---|---|
| Lite | Two single beds | 2 |
| Regular | Double + single bed | 3 |
| Deluxe | Double + single bed, premium furnishings | 3 |

### Corporate
Designed for business travel and on-site meetings.

- Minimum **3 bedrooms** required
- Includes a **conference room**
- Tiered discount on the room rate per guest:
  - ≤ 5 rooms → **5% off**
  - 6–10 rooms → **10% off**
  - > 10 rooms → **15% off**

### Event
For company events where the hotel opens to external visitors.

- Same corporate bedroom discounts apply to staff rooms
- Includes **both showrooms**
- An **event room fee** must be set by the Sales team before the reservation can be confirmed (it is not calculated by the API)

---

## Reservation Lifecycle

Reservations follow an **Intent pattern**: create a draft first, add details, then confirm.

```
pending_details → ready → confirmed
      ↓              ↓
   cancelled      cancelled
```

| Status | Meaning |
|---|---|
| `pending_details` | Created, but required fields are missing |
| `ready` | All required fields present; eligible for confirmation |
| `confirmed` | Payment initiated with Stripe; booking is locked |
| `cancelled` | Terminal state; any non-confirmed reservation can be cancelled |

**Confirmation guards** enforced by the service layer:
- All types: at least 1 room booking attached; status is `ready`
- All types: a physical room of the required tier must be free for the booking dates — returns 409 if none available
- Corporate: at least 3 rooms
- Event: `event_room_fee_cents` must be non-null

Room assignment happens at confirmation time (`SELECT … FOR UPDATE SKIP LOCKED`). Cancelling a confirmed reservation is not permitted; cancelling any other status nullifies all room assignments in the same transaction.

Concurrent confirm, patch, and cancel requests on the same reservation are serialized at the database level with `SELECT … FOR UPDATE`, so a second simultaneous confirm re-reads `status = confirmed` and receives a 409.

---

## API Endpoints

### Auth

```
POST   /auth/register               # create account → returns JWT
POST   /auth/login                  # password login → returns JWT
GET    /auth/oauth/google           # initiate Google OAuth flow → returns JWT on callback
GET    /auth/oauth/meta             # initiate Meta OAuth flow → returns JWT on callback
```

JWTs are valid for **24 hours**. All `/reservations` endpoints require `Authorization: Bearer <token>`.

### Reservations

```
POST   /reservations                # create intent → status: pending_details
GET    /reservations/{id}           # fetch intent + rooms
PATCH  /reservations/{id}           # add/remove rooms, set event_room_fee / expected_attendees;
                                    # response includes warnings[] if inventory is tight
POST   /reservations/{id}/confirm   # validate + assign rooms → initiate Stripe payment → confirmed
POST   /reservations/{id}/cancel    # cancel (any non-confirmed reservation; releases room inventory)
```

Interactive docs with request/response schemas are available at `http://localhost:8000/docs`.

---

## Tech Stack

| Layer | Choice |
|---|---|
| Framework | FastAPI |
| Database | PostgreSQL (async via SQLAlchemy) |
| Cache / queues | Redis |
| ORM | SQLAlchemy 2 (async) |
| Migrations | Alembic |
| Auth | JWT + Google OAuth + Meta OAuth |
| Payments | External Stripe microservice (httpx client) |
| Dependency management | Poetry |

The codebase is structured as a **Modulith**: a single deployable app with bounded modules (`auth`, `reservations`, `payments`). No separate services, no message buses.

---

## Getting Started

### With Docker (recommended)

**Prerequisites:** Docker and Docker Compose.

```bash
cp .env.example .env
# Edit .env — set SECRET_KEY, the OAuth credentials, and the Stripe keys.
# DATABASE_URL and REDIS_URL are provided automatically by compose.
```

```bash
docker compose up
```

That's it. On every start the container runs `alembic upgrade head` before uvicorn, so the database is always fully migrated before the API accepts traffic.

The API and interactive docs are available at `http://localhost:8000/docs`.

```bash
docker compose down        # stop (data volumes preserved)
docker compose down -v     # stop and wipe volumes (fresh database)
```

---

### Without Docker

**Prerequisites:** Python 3.12+, Poetry, PostgreSQL, Redis.

```bash
poetry install
poetry run pre-commit install
```

```bash
cp .env.example .env
# Edit .env with your credentials
```

Required environment variables:

| Variable | Description |
|---|---|
| `DATABASE_URL` | PostgreSQL connection string (async driver, e.g. `postgresql+asyncpg://...`) |
| `REDIS_URL` | Redis connection string |
| `SECRET_KEY` | JWT signing secret |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | Google OAuth app credentials |
| `META_CLIENT_ID` / `META_CLIENT_SECRET` | Meta OAuth app credentials |
| `STRIPE_SERVICE_URL` | Base URL of the Stripe microservice |
| `STRIPE_SERVICE_API_KEY` | Bearer token for the Stripe microservice |
| `ALLOWED_ORIGINS` | Comma-separated CORS origins (empty = all blocked) |

```bash
poetry run alembic upgrade head
poetry run uvicorn hotel_booking_service.main:app --reload
```

The API and interactive docs are available at `http://localhost:8000/docs`.

---

## Development

```bash
# Run all tests
poetry run pytest

# Run with coverage report
poetry run pytest --cov=hotel_booking_service --cov-report=term-missing

# Lint
poetry run flake8 .

# Run all pre-commit hooks manually
poetry run pre-commit run --all-files

# Generate a new migration after model changes
poetry run alembic revision --autogenerate -m "description"
```

### Pre-commit Hooks

Every commit automatically runs:
1. **flake8** — PEP 8 style and error detection
2. **pytest with coverage** — fails if line coverage drops below 50%

### Testing Notes

- Mock `payments/client.py` in all unit tests — never call the real Stripe microservice.
- Integration tests that need a database must use a dedicated test database.
- All critical paths must have tests: reservation creation, status transitions, confirmation rules, discount calculations.

---

## Payments

Payments are handled by an external Stripe microservice. The booking API calls it over HTTP when a reservation is confirmed. Key contract details:

- All write calls require `Authorization: Bearer <STRIPE_SERVICE_API_KEY>`
- Pass `Idempotency-Key: <uuid-v4>` on `POST /payments`, `POST /customers`, `POST /refunds`
- Amounts are always in **cents**; currency as ISO 4217 lowercase (e.g. `"usd"`)
- Rate limits: 10 req/min on writes, 30 req/min on `GET /customers/{id}`
- Retry only on `429` and `503` with exponential backoff; never retry `400/401/402/404`

See `INTEGRATION.md` for the full microservice contract.
