"""Phase 4.1a — Unit tests for the reservation service layer."""

import uuid
from datetime import date
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from hotel_booking_service.reservations.enums import BedroomTier, ReservationStatus, ReservationType
from hotel_booking_service.reservations.service import (
    _apply_discount,
    _compute_total_cents,
    _determine_status,
    cancel_reservation,
    confirm_reservation,
)


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _make_booking(tier=BedroomTier.regular, discounted_rate_cents=10_000):
    b = MagicMock()
    b.id = uuid.uuid4()
    b.tier = tier
    b.check_in = date(2026, 6, 1)
    b.check_out = date(2026, 6, 5)
    b.discounted_rate_cents = discounted_rate_cents
    b.room_id = None
    return b


def _make_reservation(
    type=ReservationType.individual,
    status=ReservationStatus.ready,
    bookings=1,
    event_fee_cents=None,
):
    r = MagicMock()
    r.id = uuid.uuid4()
    r.type = type
    r.status = status
    r.room_bookings = [_make_booking() for _ in range(bookings)]
    if type == ReservationType.event:
        details = MagicMock()
        details.event_room_fee_cents = event_fee_cents
        r.event_details = details
    else:
        r.event_details = None
    return r


def _make_db():
    db = AsyncMock()
    db.add = MagicMock()
    return db


# ─── _apply_discount ──────────────────────────────────────────────────────────

class TestApplyDiscount:
    def test_individual_no_discount(self):
        assert _apply_discount(10_000, ReservationType.individual, 20) == 10_000

    def test_individual_no_discount_regardless_of_count(self):
        assert _apply_discount(10_000, ReservationType.individual, 1) == 10_000

    def test_corporate_default_tier_5pct(self):
        assert _apply_discount(10_000, ReservationType.corporate, 3) == round(10_000 * 0.95)

    def test_corporate_mid_tier_10pct(self):
        assert _apply_discount(10_000, ReservationType.corporate, 6) == round(10_000 * 0.90)

    def test_corporate_high_tier_15pct(self):
        assert _apply_discount(10_000, ReservationType.corporate, 11) == round(10_000 * 0.85)

    def test_corporate_boundary_exactly_5_rooms_stays_at_default_tier(self):
        # 5 is NOT > 5, so stays at the default 5 % tier
        assert _apply_discount(10_000, ReservationType.corporate, 5) == round(10_000 * 0.95)

    def test_corporate_boundary_exactly_10_rooms_stays_at_mid_tier(self):
        # 10 is NOT > 10, so stays at the mid 10 % tier
        assert _apply_discount(10_000, ReservationType.corporate, 10) == round(10_000 * 0.90)

    def test_event_uses_same_discount_tiers_as_corporate(self):
        assert _apply_discount(10_000, ReservationType.event, 3) == round(10_000 * 0.95)
        assert _apply_discount(10_000, ReservationType.event, 6) == round(10_000 * 0.90)
        assert _apply_discount(10_000, ReservationType.event, 11) == round(10_000 * 0.85)


# ─── _determine_status ────────────────────────────────────────────────────────

class TestDetermineStatus:
    def test_no_rooms_is_pending(self):
        r = _make_reservation(status=ReservationStatus.pending_details, bookings=0)
        assert _determine_status(r) == ReservationStatus.pending_details

    def test_individual_with_one_room_is_ready(self):
        r = _make_reservation(type=ReservationType.individual, status=ReservationStatus.pending_details, bookings=1)
        assert _determine_status(r) == ReservationStatus.ready

    def test_corporate_fewer_than_3_rooms_is_pending(self):
        r = _make_reservation(type=ReservationType.corporate, status=ReservationStatus.pending_details, bookings=2)
        assert _determine_status(r) == ReservationStatus.pending_details

    def test_corporate_exactly_3_rooms_is_ready(self):
        r = _make_reservation(type=ReservationType.corporate, status=ReservationStatus.pending_details, bookings=3)
        assert _determine_status(r) == ReservationStatus.ready

    def test_event_without_fee_is_pending(self):
        r = _make_reservation(
            type=ReservationType.event,
            status=ReservationStatus.pending_details,
            bookings=1,
            event_fee_cents=None,
        )
        assert _determine_status(r) == ReservationStatus.pending_details

    def test_event_with_fee_is_ready(self):
        r = _make_reservation(
            type=ReservationType.event,
            status=ReservationStatus.pending_details,
            bookings=1,
            event_fee_cents=50_000,
        )
        assert _determine_status(r) == ReservationStatus.ready

    def test_confirmed_status_is_not_downgraded(self):
        r = _make_reservation(status=ReservationStatus.confirmed)
        assert _determine_status(r) == ReservationStatus.confirmed

    def test_cancelled_status_is_not_downgraded(self):
        r = _make_reservation(status=ReservationStatus.cancelled)
        assert _determine_status(r) == ReservationStatus.cancelled


# ─── _compute_total_cents ─────────────────────────────────────────────────────

class TestComputeTotalCents:
    def test_sums_all_room_rates(self):
        r = _make_reservation(bookings=0)
        r.room_bookings = [_make_booking(discounted_rate_cents=10_000), _make_booking(discounted_rate_cents=8_000)]
        assert _compute_total_cents(r) == 18_000

    def test_event_adds_fee_on_top_of_rooms(self):
        r = _make_reservation(type=ReservationType.event, bookings=0, event_fee_cents=20_000)
        r.room_bookings = [_make_booking(discounted_rate_cents=10_000)]
        assert _compute_total_cents(r) == 30_000

    def test_event_without_fee_counts_rooms_only(self):
        r = _make_reservation(type=ReservationType.event, bookings=0, event_fee_cents=None)
        r.room_bookings = [_make_booking(discounted_rate_cents=10_000)]
        assert _compute_total_cents(r) == 10_000


# ─── confirm_reservation ──────────────────────────────────────────────────────

class TestConfirmReservation:
    async def test_not_ready_raises_409(self):
        reservation = _make_reservation(status=ReservationStatus.pending_details)
        db = _make_db()

        with patch(
            "hotel_booking_service.reservations.service._load_reservation",
            new_callable=AsyncMock,
            return_value=reservation,
        ):
            with pytest.raises(HTTPException) as exc:
                await confirm_reservation(db, reservation.id, uuid.uuid4(), AsyncMock())
        assert exc.value.status_code == 409

    async def test_corporate_too_few_rooms_raises_422(self):
        reservation = _make_reservation(
            type=ReservationType.corporate, status=ReservationStatus.ready, bookings=2
        )
        db = _make_db()

        with patch(
            "hotel_booking_service.reservations.service._load_reservation",
            new_callable=AsyncMock,
            return_value=reservation,
        ):
            with pytest.raises(HTTPException) as exc:
                await confirm_reservation(db, reservation.id, uuid.uuid4(), AsyncMock())
        assert exc.value.status_code == 422

    async def test_event_missing_fee_raises_422(self):
        reservation = _make_reservation(
            type=ReservationType.event, status=ReservationStatus.ready, bookings=1, event_fee_cents=None
        )
        db = _make_db()

        with patch(
            "hotel_booking_service.reservations.service._load_reservation",
            new_callable=AsyncMock,
            return_value=reservation,
        ):
            with pytest.raises(HTTPException) as exc:
                await confirm_reservation(db, reservation.id, uuid.uuid4(), AsyncMock())
        assert exc.value.status_code == 422

    async def test_no_available_room_raises_409(self):
        reservation = _make_reservation(status=ReservationStatus.ready, bookings=1)
        db = _make_db()

        with patch(
            "hotel_booking_service.reservations.service._load_reservation",
            new_callable=AsyncMock,
            return_value=reservation,
        ):
            with patch(
                "hotel_booking_service.reservations.service._find_available_room",
                new_callable=AsyncMock,
                return_value=None,
            ):
                with pytest.raises(HTTPException) as exc:
                    await confirm_reservation(db, reservation.id, uuid.uuid4(), AsyncMock())
        assert exc.value.status_code == 409

    async def test_success_assigns_room_and_calls_stripe(self):
        from hotel_booking_service.payments.schemas import PaymentIntentResponse

        reservation = _make_reservation(status=ReservationStatus.ready, bookings=1)
        room = MagicMock()
        room.id = uuid.uuid4()

        payment_intent = PaymentIntentResponse(
            id="pi_test", amount=10_000, currency="usd",
            status="requires_confirmation", client_secret="secret_test",
        )
        stripe = AsyncMock()
        stripe.create_payment_intent = AsyncMock(return_value=payment_intent)

        post_commit = _make_reservation(status=ReservationStatus.confirmed, bookings=1)

        with patch(
            "hotel_booking_service.reservations.service._load_reservation",
            new_callable=AsyncMock,
            side_effect=[reservation, post_commit],
        ):
            with patch(
                "hotel_booking_service.reservations.service._find_available_room",
                new_callable=AsyncMock,
                return_value=room,
            ):
                result = await confirm_reservation(db=_make_db(), reservation_id=reservation.id,
                                                   guest_id=uuid.uuid4(), stripe=stripe)

        stripe.create_payment_intent.assert_called_once()
        assert reservation.room_bookings[0].room_id == room.id
        assert reservation.stripe_payment_intent_id == payment_intent.id
        assert reservation.status == ReservationStatus.confirmed
        assert result is post_commit

    async def test_concurrent_second_confirm_sees_409(self):
        """Simulates the second of two concurrent confirms: it acquires the lock but reads
        status == confirmed and must return 409."""
        already_confirmed = _make_reservation(status=ReservationStatus.confirmed)
        db = _make_db()

        with patch(
            "hotel_booking_service.reservations.service._load_reservation",
            new_callable=AsyncMock,
            return_value=already_confirmed,
        ):
            with pytest.raises(HTTPException) as exc:
                await confirm_reservation(db, already_confirmed.id, uuid.uuid4(), AsyncMock())
        assert exc.value.status_code == 409


# ─── cancel_reservation ───────────────────────────────────────────────────────

class TestCancelReservation:
    async def test_cancel_confirmed_raises_409(self):
        reservation = _make_reservation(status=ReservationStatus.confirmed)
        db = _make_db()

        with patch(
            "hotel_booking_service.reservations.service._load_reservation",
            new_callable=AsyncMock,
            return_value=reservation,
        ):
            with pytest.raises(HTTPException) as exc:
                await cancel_reservation(db, reservation.id, uuid.uuid4())
        assert exc.value.status_code == 409

    async def test_cancel_already_cancelled_raises_409(self):
        reservation = _make_reservation(status=ReservationStatus.cancelled)
        db = _make_db()

        with patch(
            "hotel_booking_service.reservations.service._load_reservation",
            new_callable=AsyncMock,
            return_value=reservation,
        ):
            with pytest.raises(HTTPException) as exc:
                await cancel_reservation(db, reservation.id, uuid.uuid4())
        assert exc.value.status_code == 409

    async def test_cancel_nullifies_room_ids_and_sets_cancelled(self):
        reservation = _make_reservation(status=ReservationStatus.ready, bookings=2)
        for booking in reservation.room_bookings:
            booking.room_id = uuid.uuid4()

        post_commit = _make_reservation(status=ReservationStatus.cancelled, bookings=2)

        with patch(
            "hotel_booking_service.reservations.service._load_reservation",
            new_callable=AsyncMock,
            side_effect=[reservation, post_commit],
        ):
            result = await cancel_reservation(_make_db(), reservation.id, uuid.uuid4())

        for booking in reservation.room_bookings:
            assert booking.room_id is None
        assert reservation.status == ReservationStatus.cancelled
        assert result is post_commit
