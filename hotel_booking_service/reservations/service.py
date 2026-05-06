import uuid
from datetime import date

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from hotel_booking_service.payments.client import StripeClient
from hotel_booking_service.payments.schemas import CreatePaymentIntentRequest
from hotel_booking_service.reservations.enums import BedroomTier, ReservationStatus, ReservationType
from hotel_booking_service.reservations.models import EventReservationDetails, ReservationIntent, Room, RoomBooking
from hotel_booking_service.reservations.schemas import PatchReservationRequest

_CORPORATE_MIN_ROOMS = 3
_DISCOUNT_THRESHOLD_HIGH = 10
_DISCOUNT_THRESHOLD_MID = 5
_MULTIPLIER_HIGH = 0.85
_MULTIPLIER_MID = 0.90
_MULTIPLIER_DEFAULT = 0.95
_PAYMENT_CURRENCY = "usd"


def _discount_multiplier(room_count: int) -> float:
    if room_count > _DISCOUNT_THRESHOLD_HIGH:
        return _MULTIPLIER_HIGH
    if room_count > _DISCOUNT_THRESHOLD_MID:
        return _MULTIPLIER_MID
    return _MULTIPLIER_DEFAULT


def _apply_discount(base_rate_cents: int, reservation_type: ReservationType, room_count: int) -> int:
    if reservation_type == ReservationType.individual:
        return base_rate_cents
    return round(base_rate_cents * _discount_multiplier(room_count))


def _determine_status(reservation: ReservationIntent) -> ReservationStatus:
    if reservation.status in (ReservationStatus.confirmed, ReservationStatus.cancelled):
        return reservation.status
    room_count = len(reservation.room_bookings)
    if room_count == 0:
        return ReservationStatus.pending_details
    if reservation.type == ReservationType.corporate and room_count < _CORPORATE_MIN_ROOMS:
        return ReservationStatus.pending_details
    if reservation.type == ReservationType.event:
        if not reservation.event_details or reservation.event_details.event_room_fee_cents is None:
            return ReservationStatus.pending_details
    return ReservationStatus.ready


def _compute_total_cents(reservation: ReservationIntent) -> int:
    total = sum(rb.discounted_rate_cents for rb in reservation.room_bookings)
    if reservation.event_details and reservation.event_details.event_room_fee_cents is not None:
        total += reservation.event_details.event_room_fee_cents
    return total


async def _find_available_room(
    db: AsyncSession,
    tier: BedroomTier,
    check_in: date,
    check_out: date,
    exclude_ids: set[uuid.UUID] | None = None,
    lock: bool = True,
) -> Room | None:
    occupied = (
        select(RoomBooking.room_id)
        .where(
            RoomBooking.room_id.isnot(None),
            func.daterange(RoomBooking.check_in, RoomBooking.check_out).op("&&")(
                func.daterange(check_in, check_out)
            ),
        )
    )
    conditions = [Room.tier == tier, Room.id.not_in(occupied)]
    if exclude_ids:
        conditions.append(Room.id.not_in(list(exclude_ids)))
    stmt = select(Room).where(*conditions).limit(1)
    if lock:
        stmt = stmt.with_for_update(skip_locked=True)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def _load_reservation(
    db: AsyncSession,
    reservation_id: uuid.UUID,
    guest_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> ReservationIntent:
    stmt = (
        select(ReservationIntent)
        .options(
            selectinload(ReservationIntent.room_bookings),
            selectinload(ReservationIntent.event_details),
        )
        .where(ReservationIntent.id == reservation_id, ReservationIntent.guest_id == guest_id)
    )
    if for_update:
        stmt = stmt.with_for_update()
    result = await db.execute(stmt)
    reservation = result.scalar_one_or_none()
    if reservation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reservation not found")
    return reservation


async def create_reservation(
    db: AsyncSession,
    reservation_type: ReservationType,
    guest_id: uuid.UUID,
    expected_attendees: int | None,
) -> ReservationIntent:
    if reservation_type == ReservationType.event and expected_attendees is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="expected_attendees is required for event reservations",
        )

    reservation = ReservationIntent(
        type=reservation_type,
        guest_id=guest_id,
        status=ReservationStatus.pending_details,
    )
    db.add(reservation)
    await db.flush()

    if reservation_type == ReservationType.event:
        db.add(EventReservationDetails(
            reservation_id=reservation.id,
            expected_attendees=expected_attendees,
        ))

    await db.commit()
    return await _load_reservation(db, reservation.id, guest_id)


async def get_reservation(
    db: AsyncSession, reservation_id: uuid.UUID, guest_id: uuid.UUID
) -> ReservationIntent:
    return await _load_reservation(db, reservation_id, guest_id)


async def patch_reservation(
    db: AsyncSession,
    reservation_id: uuid.UUID,
    guest_id: uuid.UUID,
    patch: PatchReservationRequest,
) -> tuple[ReservationIntent, list[str]]:
    reservation = await _load_reservation(db, reservation_id, guest_id, for_update=True)

    if reservation.status in (ReservationStatus.confirmed, ReservationStatus.cancelled):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot modify a {reservation.status} reservation",
        )

    if patch.room_ids_to_remove:
        remove_ids = set(patch.room_ids_to_remove)
        reservation.room_bookings = [rb for rb in reservation.room_bookings if rb.id not in remove_ids]

    new_total_count = len(reservation.room_bookings) + (len(patch.rooms_to_add) if patch.rooms_to_add else 0)

    warnings: list[str] = []
    if patch.rooms_to_add:
        for room_data in patch.rooms_to_add:
            db.add(RoomBooking(
                reservation_id=reservation.id,
                tier=room_data.tier,
                guest_count=room_data.guest_count,
                check_in=room_data.check_in,
                check_out=room_data.check_out,
                discounted_rate_cents=_apply_discount(
                    room_data.base_rate_cents, reservation.type, new_total_count
                ),
            ))

        for room_data in patch.rooms_to_add:
            available = await _find_available_room(
                db, room_data.tier, room_data.check_in, room_data.check_out, lock=False
            )
            if available is None:
                warnings.append(
                    f"No rooms of tier '{room_data.tier}' currently available for "
                    f"{room_data.check_in} – {room_data.check_out}; confirmation may fail"
                )

    if reservation.type == ReservationType.event and reservation.event_details is not None:
        if patch.event_room_fee_cents is not None:
            reservation.event_details.event_room_fee_cents = patch.event_room_fee_cents
        if patch.expected_attendees is not None:
            reservation.event_details.expected_attendees = patch.expected_attendees

    await db.commit()
    reservation = await _load_reservation(db, reservation_id, guest_id)
    reservation.status = _determine_status(reservation)
    await db.commit()
    return await _load_reservation(db, reservation_id, guest_id), warnings


async def confirm_reservation(
    db: AsyncSession,
    reservation_id: uuid.UUID,
    guest_id: uuid.UUID,
    stripe: StripeClient,
) -> ReservationIntent:
    reservation = await _load_reservation(db, reservation_id, guest_id, for_update=True)

    if reservation.status != ReservationStatus.ready:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Reservation must be 'ready' to confirm, current status: {reservation.status}",
        )

    if reservation.type == ReservationType.corporate and len(reservation.room_bookings) < _CORPORATE_MIN_ROOMS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Corporate reservations require at least 3 rooms",
        )

    if reservation.type == ReservationType.event:
        if not reservation.event_details or reservation.event_details.event_room_fee_cents is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Event room fee must be set before confirming",
            )

    assigned_room_ids: set[uuid.UUID] = set()
    for booking in reservation.room_bookings:
        room = await _find_available_room(
            db, booking.tier, booking.check_in, booking.check_out, exclude_ids=assigned_room_ids
        )
        if room is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"No available room of tier '{booking.tier}' for the requested dates",
            )
        booking.room_id = room.id
        assigned_room_ids.add(room.id)

    total = _compute_total_cents(reservation)

    payment_intent = await stripe.create_payment_intent(
        CreatePaymentIntentRequest(
            amount=total,
            currency=_PAYMENT_CURRENCY,
            metadata={"reservation_id": str(reservation.id)},
        )
    )

    reservation.stripe_payment_intent_id = payment_intent.id
    reservation.total_amount_cents = total
    reservation.status = ReservationStatus.confirmed

    await db.commit()
    return await _load_reservation(db, reservation_id, guest_id)


async def cancel_reservation(
    db: AsyncSession,
    reservation_id: uuid.UUID,
    guest_id: uuid.UUID,
) -> ReservationIntent:
    reservation = await _load_reservation(db, reservation_id, guest_id, for_update=True)

    if reservation.status == ReservationStatus.confirmed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot cancel a confirmed reservation",
        )
    if reservation.status == ReservationStatus.cancelled:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Reservation is already cancelled",
        )

    reservation.status = ReservationStatus.cancelled
    for booking in reservation.room_bookings:
        booking.room_id = None
    await db.commit()
    return await _load_reservation(db, reservation_id, guest_id)
