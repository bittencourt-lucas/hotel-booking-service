import uuid
from datetime import date, datetime

from sqlalchemy import BigInteger, Date, DateTime, ForeignKey, Integer, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from hotel_booking_service.database import Base
from hotel_booking_service.reservations.enums import BedroomTier, ReservationStatus, ReservationType


class Room(Base):
    __tablename__ = "rooms"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tier: Mapped[BedroomTier] = mapped_column(String(10), nullable=False, index=True)
    room_number: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)


class ReservationIntent(Base):
    __tablename__ = "reservation_intents"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    type: Mapped[ReservationType] = mapped_column(String(20), nullable=False)
    status: Mapped[ReservationStatus] = mapped_column(
        String(20), nullable=False, default=ReservationStatus.pending_details
    )
    guest_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    stripe_payment_intent_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    total_amount_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    room_bookings: Mapped[list["RoomBooking"]] = relationship(
        "RoomBooking", back_populates="reservation", cascade="all, delete-orphan"
    )
    event_details: Mapped["EventReservationDetails | None"] = relationship(
        "EventReservationDetails", back_populates="reservation", cascade="all, delete-orphan", uselist=False
    )


class RoomBooking(Base):
    __tablename__ = "room_bookings"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    reservation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("reservation_intents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    room_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("rooms.id", ondelete="SET NULL"), nullable=True, index=True
    )
    tier: Mapped[BedroomTier] = mapped_column(String(10), nullable=False)
    guest_count: Mapped[int] = mapped_column(Integer, nullable=False)
    check_in: Mapped[date] = mapped_column(Date, nullable=False)
    check_out: Mapped[date] = mapped_column(Date, nullable=False)
    discounted_rate_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)

    reservation: Mapped[ReservationIntent] = relationship("ReservationIntent", back_populates="room_bookings")
    room: Mapped["Room | None"] = relationship("Room")


class EventReservationDetails(Base):
    __tablename__ = "event_reservation_details"

    reservation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("reservation_intents.id", ondelete="CASCADE"), primary_key=True
    )
    expected_attendees: Mapped[int] = mapped_column(Integer, nullable=False)
    event_room_fee_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    reservation: Mapped[ReservationIntent] = relationship("ReservationIntent", back_populates="event_details")
