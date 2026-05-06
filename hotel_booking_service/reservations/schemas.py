import uuid
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

from hotel_booking_service.reservations.enums import BedroomTier, ReservationStatus, ReservationType


class RoomBookingCreate(BaseModel):
    tier: BedroomTier
    guest_count: int = Field(..., ge=1)
    check_in: date
    check_out: date
    base_rate_cents: int = Field(..., ge=1)


class RoomBookingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    reservation_id: uuid.UUID
    tier: BedroomTier
    guest_count: int
    check_in: date
    check_out: date
    discounted_rate_cents: int


class EventDetailsResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    reservation_id: uuid.UUID
    expected_attendees: int
    event_room_fee_cents: int | None


class ReservationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    type: ReservationType
    status: ReservationStatus
    guest_id: uuid.UUID
    stripe_payment_intent_id: str | None
    total_amount_cents: int | None
    created_at: datetime
    updated_at: datetime
    room_bookings: list[RoomBookingResponse]
    event_details: EventDetailsResponse | None
    warnings: list[str] = []


class CreateReservationRequest(BaseModel):
    type: ReservationType
    expected_attendees: int | None = Field(None, ge=1)


class PatchReservationRequest(BaseModel):
    rooms_to_add: list[RoomBookingCreate] | None = None
    room_ids_to_remove: list[uuid.UUID] | None = None
    event_room_fee_cents: int | None = None
    expected_attendees: int | None = Field(None, ge=1)
