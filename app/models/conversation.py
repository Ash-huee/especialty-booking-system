"""Conversation request/response data structures (Phase 3).

Database contract (from `001_initial_schema.sql`, preserved as-is):
* channel is one of 'facebook', 'website', 'sms', 'local_test'.
* conversation status is one of 'active', 'closed', 'human_handoff'.
* message sender is one of 'customer', 'assistant', 'staff', 'system'.

Phase 3 implements the `local_test` channel only; the other channels and
the 'assistant' sender are reserved for future phases (Messenger, Gemini).
The task-level names ACTIVE/CLOSED/HUMAN_HANDOFF and CUSTOMER/SYSTEM/STAFF
map to these lowercase database values.
"""

from dataclasses import dataclass, field

from pydantic import BaseModel

from app.models.booking import ValidationError

# Conversation statuses exactly as stored in the database.
STATUS_ACTIVE = "active"
STATUS_CLOSED = "closed"
STATUS_HUMAN_HANDOFF = "human_handoff"
CONVERSATION_STATUSES = {STATUS_ACTIVE, STATUS_CLOSED, STATUS_HUMAN_HANDOFF}

# Local-test HTTP endpoints accept local_test only; Facebook Messenger arrives
# through the verified /webhooks/facebook route (Phase 4D).
CHANNEL_LOCAL_TEST = "local_test"
CHANNEL_FACEBOOK = "facebook"
SUPPORTED_CHANNELS = {CHANNEL_LOCAL_TEST}

# Senders used in Phase 3 & 4B. 'assistant' is used by Gemini/AI-assisted replies.
SENDER_CUSTOMER = "customer"
SENDER_ASSISTANT = "assistant"
SENDER_STAFF = "staff"
SENDER_SYSTEM = "system"
SUPPORTED_SENDERS = {SENDER_CUSTOMER, SENDER_ASSISTANT, SENDER_STAFF, SENDER_SYSTEM}


class ConversationMessageRequest(BaseModel):
    """Incoming local-test customer message (shape only, no decisions)."""

    customer_name: str = ""
    customer_phone: str = ""
    customer_email: str | None = ""
    channel: str = CHANNEL_LOCAL_TEST
    message: str = ""


@dataclass
class ConversationMessageResult:
    """Outcome of the local-test message flow."""

    status: str = "success"
    conversation_id: str = ""
    customer_id: str = ""
    message_id: str = ""
    conversation_status: str = STATUS_ACTIVE
    created_new_conversation: bool = False
    created_new_customer: bool = False


@dataclass
class ConversationValidationFailure:
    """Invalid request — safe to show the caller."""

    status: str = "validation_error"
    errors: list[ValidationError] = field(default_factory=list)


@dataclass
class ConversationError:
    """Database or configuration failure — never leaks internals."""

    status: str = "error"
    detail: str = "The conversation service is unavailable."


@dataclass
class AIConversationMessageResult:
    """Outcome of the Phase 4B AI-assisted conversation flow."""

    status: str = "success"
    conversation_id: str = ""
    customer_id: str = ""
    customer_message_id: str = ""
    assistant_message_id: str = ""
    reply: str = ""
    intent: str = "UNKNOWN"
    conversation_status: str = STATUS_ACTIVE
    confirmation_status: str = "NONE"
    created_booking_id: str | None = None
    booking_status: str | None = None
    estimated_price: str | None = None
    missing_fields: list[str] = field(default_factory=list)
    requires_human: bool = False
    handoff_reason: str | None = None
    created_new_conversation: bool = False
    created_new_customer: bool = False
