import enum


class ReservationType(str, enum.Enum):
    individual = "individual"
    corporate = "corporate"
    event = "event"


class ReservationStatus(str, enum.Enum):
    pending_details = "pending_details"
    ready = "ready"
    confirmed = "confirmed"
    cancelled = "cancelled"


class BedroomTier(str, enum.Enum):
    lite = "lite"
    regular = "regular"
    deluxe = "deluxe"
