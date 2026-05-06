import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from hotel_booking_service.auth.dependencies import get_current_user
from hotel_booking_service.auth.models import User
from hotel_booking_service.database import get_db
from hotel_booking_service.payments.client import StripeClient, get_stripe_client
from hotel_booking_service.reservations import service
from hotel_booking_service.reservations.schemas import (
    CreateReservationRequest,
    PatchReservationRequest,
    ReservationResponse,
)

router = APIRouter(prefix="/reservations", tags=["reservations"])


@router.post("", response_model=ReservationResponse, status_code=status.HTTP_201_CREATED)
async def create_reservation(
    body: CreateReservationRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ReservationResponse:
    reservation = await service.create_reservation(
        db=db,
        reservation_type=body.type,
        guest_id=current_user.id,
        expected_attendees=body.expected_attendees,
    )
    return ReservationResponse.model_validate(reservation)


@router.get("/{reservation_id}", response_model=ReservationResponse)
async def get_reservation(
    reservation_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ReservationResponse:
    reservation = await service.get_reservation(db=db, reservation_id=reservation_id, guest_id=current_user.id)
    return ReservationResponse.model_validate(reservation)


@router.patch("/{reservation_id}", response_model=ReservationResponse)
async def patch_reservation(
    reservation_id: uuid.UUID,
    body: PatchReservationRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ReservationResponse:
    reservation, warnings = await service.patch_reservation(
        db=db,
        reservation_id=reservation_id,
        guest_id=current_user.id,
        patch=body,
    )
    response = ReservationResponse.model_validate(reservation)
    response.warnings = warnings
    return response


@router.post("/{reservation_id}/confirm", response_model=ReservationResponse)
async def confirm_reservation(
    reservation_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    stripe: StripeClient = Depends(get_stripe_client),
) -> ReservationResponse:
    reservation = await service.confirm_reservation(
        db=db,
        reservation_id=reservation_id,
        guest_id=current_user.id,
        stripe=stripe,
    )
    return ReservationResponse.model_validate(reservation)


@router.post("/{reservation_id}/cancel", response_model=ReservationResponse)
async def cancel_reservation(
    reservation_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ReservationResponse:
    reservation = await service.cancel_reservation(
        db=db,
        reservation_id=reservation_id,
        guest_id=current_user.id,
    )
    return ReservationResponse.model_validate(reservation)
