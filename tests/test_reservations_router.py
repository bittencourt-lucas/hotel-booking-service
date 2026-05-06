"""Phase 4.2 — Router & integration tests for the reservations API."""

import uuid
from datetime import date, datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient

from hotel_booking_service.auth.dependencies import get_current_user
from hotel_booking_service.database import get_db
from hotel_booking_service.main import app
from hotel_booking_service.payments.client import get_stripe_client
from hotel_booking_service.reservations.enums import BedroomTier, ReservationStatus, ReservationType

_TRANSPORT = ASGITransport(app=app)
_BASE = "http://test"
_SVC = "hotel_booking_service.reservations.service"

TEST_USER_ID = uuid.uuid4()

_ROOM_PAYLOAD = {
    "tier": "regular",
    "guest_count": 2,
    "check_in": "2026-07-01",
    "check_out": "2026-07-05",
    "base_rate_cents": 10_000,
}


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _make_user():
    u = MagicMock()
    u.id = TEST_USER_ID
    u.email = "guest@example.com"
    return u


def _make_booking(reservation_id):
    b = MagicMock()
    b.id = uuid.uuid4()
    b.reservation_id = reservation_id
    b.tier = BedroomTier.regular
    b.guest_count = 2
    b.check_in = date(2026, 7, 1)
    b.check_out = date(2026, 7, 5)
    b.discounted_rate_cents = 10_000
    return b


def _make_reservation(
    type=ReservationType.individual,
    status=ReservationStatus.pending_details,
    room_count=0,
    event_fee_cents=None,
    stripe_id=None,
    total=None,
):
    r = MagicMock()
    r.id = uuid.uuid4()
    r.type = type
    r.status = status
    r.guest_id = TEST_USER_ID
    r.stripe_payment_intent_id = stripe_id
    r.total_amount_cents = total
    r.created_at = datetime.now(timezone.utc)
    r.updated_at = datetime.now(timezone.utc)
    r.room_bookings = [_make_booking(r.id) for _ in range(room_count)]
    if type == ReservationType.event:
        ed = MagicMock()
        ed.reservation_id = r.id
        ed.expected_attendees = 50
        ed.event_room_fee_cents = event_fee_cents
        r.event_details = ed
    else:
        r.event_details = None
    return r


# ─── Fixtures ─────────────────────────────────────────────────────────────────

@pytest.fixture
async def client():
    async def _db():
        yield AsyncMock()

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = _make_user
    app.dependency_overrides[get_stripe_client] = lambda: AsyncMock()

    async with AsyncClient(transport=_TRANSPORT, base_url=_BASE) as c:
        yield c

    app.dependency_overrides.clear()


# ─── Individual reservation flow ──────────────────────────────────────────────

class TestIndividualFlow:
    async def test_create_patch_confirm(self, client):
        created = _make_reservation(type=ReservationType.individual)
        patched = _make_reservation(
            type=ReservationType.individual, status=ReservationStatus.ready, room_count=1
        )
        patched.id = created.id
        confirmed = _make_reservation(
            type=ReservationType.individual, status=ReservationStatus.confirmed,
            room_count=1, stripe_id="pi_ind_test", total=10_000,
        )
        confirmed.id = created.id

        with patch(f"{_SVC}.create_reservation", AsyncMock(return_value=created)):
            resp = await client.post("/reservations", json={"type": "individual"})
        assert resp.status_code == 201
        assert resp.json()["status"] == "pending_details"
        assert resp.json()["type"] == "individual"

        rid = str(created.id)

        with patch(f"{_SVC}.patch_reservation", AsyncMock(return_value=(patched, []))):
            resp = await client.patch(f"/reservations/{rid}", json={"rooms_to_add": [_ROOM_PAYLOAD]})
        assert resp.status_code == 200
        assert resp.json()["status"] == "ready"
        assert resp.json()["warnings"] == []

        with patch(f"{_SVC}.confirm_reservation", AsyncMock(return_value=confirmed)):
            resp = await client.post(f"/reservations/{rid}/confirm")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "confirmed"
        assert body["stripe_payment_intent_id"] == "pi_ind_test"
        assert body["total_amount_cents"] == 10_000


# ─── Corporate reservation flow ───────────────────────────────────────────────

class TestCorporateFlow:
    async def test_create_patch_3rooms_confirm(self, client):
        created = _make_reservation(type=ReservationType.corporate)
        patched = _make_reservation(
            type=ReservationType.corporate, status=ReservationStatus.ready, room_count=3
        )
        patched.id = created.id
        confirmed = _make_reservation(
            type=ReservationType.corporate, status=ReservationStatus.confirmed,
            room_count=3, stripe_id="pi_corp_test", total=28_500,
        )
        confirmed.id = created.id

        with patch(f"{_SVC}.create_reservation", AsyncMock(return_value=created)):
            resp = await client.post("/reservations", json={"type": "corporate"})
        assert resp.status_code == 201
        assert resp.json()["status"] == "pending_details"

        rid = str(created.id)
        three_rooms = {"rooms_to_add": [_ROOM_PAYLOAD, _ROOM_PAYLOAD, _ROOM_PAYLOAD]}

        with patch(f"{_SVC}.patch_reservation", AsyncMock(return_value=(patched, []))):
            resp = await client.patch(f"/reservations/{rid}", json=three_rooms)
        assert resp.status_code == 200
        assert resp.json()["status"] == "ready"
        assert len(resp.json()["room_bookings"]) == 3

        with patch(f"{_SVC}.confirm_reservation", AsyncMock(return_value=confirmed)):
            resp = await client.post(f"/reservations/{rid}/confirm")
        assert resp.status_code == 200
        assert resp.json()["status"] == "confirmed"
        assert resp.json()["total_amount_cents"] == 28_500


# ─── Event reservation flow ───────────────────────────────────────────────────

class TestEventFlow:
    async def test_create_patch_with_fee_confirm(self, client):
        created = _make_reservation(type=ReservationType.event)
        patched = _make_reservation(
            type=ReservationType.event, status=ReservationStatus.ready,
            room_count=1, event_fee_cents=500_000,
        )
        patched.id = created.id
        confirmed = _make_reservation(
            type=ReservationType.event, status=ReservationStatus.confirmed,
            room_count=1, event_fee_cents=500_000,
            stripe_id="pi_event_test", total=510_000,
        )
        confirmed.id = created.id

        with patch(f"{_SVC}.create_reservation", AsyncMock(return_value=created)):
            resp = await client.post("/reservations", json={
                "type": "event", "expected_attendees": 100,
            })
        assert resp.status_code == 201

        rid = str(created.id)

        with patch(f"{_SVC}.patch_reservation", AsyncMock(return_value=(patched, []))):
            resp = await client.patch(f"/reservations/{rid}", json={
                "rooms_to_add": [_ROOM_PAYLOAD],
                "event_room_fee_cents": 500_000,
            })
        assert resp.status_code == 200
        assert resp.json()["status"] == "ready"
        assert resp.json()["event_details"]["event_room_fee_cents"] == 500_000

        with patch(f"{_SVC}.confirm_reservation", AsyncMock(return_value=confirmed)):
            resp = await client.post(f"/reservations/{rid}/confirm")
        assert resp.status_code == 200
        assert resp.json()["status"] == "confirmed"
        assert resp.json()["total_amount_cents"] == 510_000


# ─── Error cases ──────────────────────────────────────────────────────────────

class TestReservationErrors:
    async def test_create_event_without_attendees_returns_422(self, client):
        with patch(
            f"{_SVC}.create_reservation",
            AsyncMock(side_effect=HTTPException(status_code=422, detail="expected_attendees required")),
        ):
            resp = await client.post("/reservations", json={"type": "event"})
        assert resp.status_code == 422

    async def test_get_nonexistent_reservation_returns_404(self, client):
        rid = uuid.uuid4()
        with patch(
            f"{_SVC}.get_reservation",
            AsyncMock(side_effect=HTTPException(status_code=404, detail="Reservation not found")),
        ):
            resp = await client.get(f"/reservations/{rid}")
        assert resp.status_code == 404

    async def test_get_reservation_success(self, client):
        reservation = _make_reservation(
            type=ReservationType.individual, status=ReservationStatus.ready, room_count=1
        )
        with patch(f"{_SVC}.get_reservation", AsyncMock(return_value=reservation)):
            resp = await client.get(f"/reservations/{reservation.id}")
        assert resp.status_code == 200
        assert resp.json()["id"] == str(reservation.id)

    async def test_patch_confirmed_reservation_returns_409(self, client):
        rid = uuid.uuid4()
        with patch(
            f"{_SVC}.patch_reservation",
            AsyncMock(side_effect=HTTPException(status_code=409, detail="Cannot modify a confirmed reservation")),
        ):
            resp = await client.patch(f"/reservations/{rid}", json={"rooms_to_add": [_ROOM_PAYLOAD]})
        assert resp.status_code == 409

    async def test_patch_warns_when_no_inventory(self, client):
        rid = uuid.uuid4()
        reservation = _make_reservation(
            type=ReservationType.individual, status=ReservationStatus.ready, room_count=1
        )
        reservation.id = rid
        warnings = [
            "No rooms of tier 'regular' currently available for 2026-07-01 – 2026-07-05; confirmation may fail"
        ]
        with patch(f"{_SVC}.patch_reservation", AsyncMock(return_value=(reservation, warnings))):
            resp = await client.patch(f"/reservations/{rid}", json={"rooms_to_add": [_ROOM_PAYLOAD]})
        assert resp.status_code == 200
        assert len(resp.json()["warnings"]) == 1

    async def test_confirm_not_ready_returns_409(self, client):
        rid = uuid.uuid4()
        with patch(
            f"{_SVC}.confirm_reservation",
            AsyncMock(side_effect=HTTPException(
                status_code=409, detail="Reservation must be 'ready' to confirm"
            )),
        ):
            resp = await client.post(f"/reservations/{rid}/confirm")
        assert resp.status_code == 409

    async def test_confirm_event_missing_fee_returns_422(self, client):
        rid = uuid.uuid4()
        with patch(
            f"{_SVC}.confirm_reservation",
            AsyncMock(side_effect=HTTPException(status_code=422, detail="Event room fee must be set")),
        ):
            resp = await client.post(f"/reservations/{rid}/confirm")
        assert resp.status_code == 422

    async def test_confirm_corporate_too_few_rooms_returns_422(self, client):
        rid = uuid.uuid4()
        with patch(
            f"{_SVC}.confirm_reservation",
            AsyncMock(side_effect=HTTPException(
                status_code=422, detail="Corporate reservations require at least 3 rooms"
            )),
        ):
            resp = await client.post(f"/reservations/{rid}/confirm")
        assert resp.status_code == 422

    async def test_cancel_confirmed_reservation_returns_409(self, client):
        rid = uuid.uuid4()
        with patch(
            f"{_SVC}.cancel_reservation",
            AsyncMock(side_effect=HTTPException(status_code=409, detail="Cannot cancel a confirmed reservation")),
        ):
            resp = await client.post(f"/reservations/{rid}/cancel")
        assert resp.status_code == 409

    async def test_cancel_success(self, client):
        cancelled = _make_reservation(
            type=ReservationType.individual, status=ReservationStatus.cancelled
        )
        with patch(f"{_SVC}.cancel_reservation", AsyncMock(return_value=cancelled)):
            resp = await client.post(f"/reservations/{cancelled.id}/cancel")
        assert resp.status_code == 200
        assert resp.json()["status"] == "cancelled"

    async def test_unauthenticated_request_returns_401(self):
        async with AsyncClient(transport=_TRANSPORT, base_url=_BASE) as c:
            resp = await c.post("/reservations", json={"type": "individual"})
        assert resp.status_code == 401
