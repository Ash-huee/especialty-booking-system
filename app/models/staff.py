"""Staff workflow request/response structures (Phase 4C)."""

from dataclasses import dataclass, field
from decimal import Decimal

from pydantic import BaseModel

from app.models.booking import ValidationError

BOOKING_STATUS_TRANSITIONS: dict[str, set[str]] = {
    "PENDING": {"CONFIRMED", "CANCELLED", "HUMAN_HANDOFF"},
    "AWAITING_CONFIRMATION": {"CONFIRMED", "CANCELLED", "HUMAN_HANDOFF"},
    "HUMAN_HANDOFF": {"CONFIRMED", "CANCELLED"},
    "CONFIRMED": {"COMPLETED", "CANCELLED"},
    "CANCELLED": set(),
    "COMPLETED": set(),
}

SUPPORTED_PAYMENT_STATUSES = {
    "UNPAID",
    "PENDING",
    "PARTIAL",
    "PAID",
    "REFUNDED",
}


class StaffBookingDecisionRequest(BaseModel):
    """Input for staff booking approval, cancellation, or completion."""

    reviewed_by: str = ""
    staff_notes: str | None = None


class StaffPaymentStatusRequest(BaseModel):
    """Input for staff updating booking payment status (PAID/UNPAID/etc.)."""

    payment_status: str
    reviewed_by: str = ""
    staff_notes: str | None = None


class StaffDeliveryFeeRequest(BaseModel):
    """Input for staff confirming the delivery fee on a DELIVERY order."""

    delivery_fee: Decimal
    reviewed_by: str = ""
    staff_notes: str | None = None


class StaffConversationReplyRequest(BaseModel):
    """Input for staff replying to a conversation and optionally updating status."""

    reviewed_by: str = ""
    message: str = ""
    new_status: str | None = None


class StaffCreateDeliveryBookingRequest(BaseModel):
    """Input for staff finalizing a DELIVERY order from a handoff conversation draft."""

    delivery_fee: Decimal
    reviewed_by: str = ""
    staff_notes: str | None = None
    reply_message: str | None = None
    new_conversation_status: str | None = "active"


@dataclass
class StaffBookingActionResult:
    """Successful staff booking mutation."""

    status: str = "success"
    booking: dict = field(default_factory=dict)


@dataclass
class StaffConversationReplyResult:
    """Successful staff reply / status update."""

    status: str = "success"
    conversation: dict = field(default_factory=dict)
    message: dict = field(default_factory=dict)


@dataclass
class StaffDeliveryBookingResult:
    """Successful creation of a DELIVERY booking from a conversation draft."""

    status: str = "success"
    booking_id: str = ""
    booking_status: str = "PENDING"
    delivery_fee: str = "0.00"
    estimated_price: str = "0.00"
    conversation: dict = field(default_factory=dict)
    message: dict = field(default_factory=dict)


@dataclass
class StaffValidationFailure:
    """Deterministic business-rule rejection."""

    status: str = "validation_error"
    errors: list[ValidationError] = field(default_factory=list)


@dataclass
class StaffNotFound:
    """Target booking or conversation was not found."""

    status: str = "not_found"
    detail: str = "Resource not found."
