"""Structured AI response contract models (Phase 4B, per docs/ai-contract-v1.md).

Strict Pydantic validation for Gemini's structured JSON output.
Unknown fields are forbidden (`extra="forbid"`), and extracted_data
deliberately excludes all price fields so Gemini can never supply or
override prices.
"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

AIIntent = Literal[
    "GREETING",
    "BOOK_EVENT",
    "ORDER_FOOD",
    "ASK_PACKAGES",
    "ASK_FOOD_ITEMS",
    "MODIFY_REQUEST",
    "CANCEL_REQUEST",
    "GENERAL_INQUIRY",
    "HUMAN_HANDOFF",
    "UNKNOWN",
]

AIConfirmationSignal = Literal[
    "NONE",
    "CONFIRMED",
    "REJECTED",
    "CHANGE_REQUESTED",
    "AMBIGUOUS",
]

AIMissingField = Literal[
    "booking_type",
    "service_type",
    "event_type",
    "event_date",
    "event_time",
    "event_location",
    "guest_count",
    "selected_package",
    "food_items",
    "item_quantities",
    "fulfillment_method",
    "delivery_address",
    "customer_name",
    "customer_phone",
    "customer_email",
    "explicit_confirmation",
]

AIBookingType = Literal["EVENT", "FOOD_ORDER"]
AIServiceType = Literal[
    "catering",
    "food_trays",
    "party_package",
    "individual_food_order",
]
AIFulfillmentMethod = Literal["PICKUP", "DELIVERY"]


class AIFoodItemExtract(BaseModel):
    """One food item explicitly requested by the customer (no price field)."""

    model_config = ConfigDict(extra="forbid")

    item_name: str = Field(min_length=1)
    quantity: int | None = Field(default=None, ge=1)


class AIExtractedData(BaseModel):
    """Explicitly stated customer fields only (never unverified guesses)."""

    model_config = ConfigDict(extra="forbid")

    customer_name: str | None = None
    customer_phone: str | None = None
    customer_email: str | None = None
    booking_type: AIBookingType | None = None
    service_type: AIServiceType | None = None
    event_type: str | None = None
    event_date: str | None = None
    event_time: str | None = None
    event_location: str | None = None
    guest_count: int | None = Field(default=None, ge=1)
    selected_package_name: str | None = None
    food_items: list[AIFoodItemExtract] = Field(default_factory=list)
    fulfillment_method: AIFulfillmentMethod | None = None
    delivery_address: str | None = None
    special_instructions: str | None = None
    target_booking_reference: str | None = None


class AICandidateField(BaseModel):
    """One inferred or uncertain value kept isolated from verified fields."""

    model_config = ConfigDict(extra="forbid")

    field: str = Field(min_length=1)
    raw_phrase: str
    reason_unverified: str


class AIInferredOrUnverified(BaseModel):
    """Container for tentative interpretations never promoted without clarification."""

    model_config = ConfigDict(extra="forbid")

    notes: str | None = None
    candidate_fields: list[AICandidateField] = Field(default_factory=list)


class AIContractResponse(BaseModel):
    """Top-level structured AI response enforced on Gemini output."""

    model_config = ConfigDict(extra="forbid")

    intent: AIIntent
    possible_intents: list[AIIntent] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    extracted_data: AIExtractedData
    inferred_or_unverified: AIInferredOrUnverified
    missing_fields: list[AIMissingField] = Field(default_factory=list)
    requires_clarification: bool
    clarification_question: str | None = None
    customer_confirmation_signal: AIConfirmationSignal
    requires_human: bool
    handoff_reason: str | None = None

    @model_validator(mode="after")
    def _validate_consistency(self) -> "AIContractResponse":
        if self.requires_human and not (self.handoff_reason or "").strip():
            raise ValueError(
                "handoff_reason must be non-blank when requires_human is true."
            )
        if (
            self.requires_clarification
            and not (self.clarification_question or "").strip()
        ):
            raise ValueError(
                "clarification_question must be non-blank when requires_clarification is true."
            )
        if (
            self.intent == "UNKNOWN"
            and not self.requires_clarification
            and not self.requires_human
        ):
            raise ValueError(
                "UNKNOWN intent must set requires_clarification or requires_human."
            )
        return self


INTENT_ENUM = [
    "GREETING",
    "BOOK_EVENT",
    "ORDER_FOOD",
    "ASK_PACKAGES",
    "ASK_FOOD_ITEMS",
    "MODIFY_REQUEST",
    "CANCEL_REQUEST",
    "GENERAL_INQUIRY",
    "HUMAN_HANDOFF",
    "UNKNOWN",
]


def get_gemini_response_json_schema() -> dict[str, Any]:
    """Return a Gemini-compatible JSON Schema matching AIContractResponse."""
    return {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "intent",
            "possible_intents",
            "confidence",
            "extracted_data",
            "inferred_or_unverified",
            "missing_fields",
            "requires_clarification",
            "clarification_question",
            "customer_confirmation_signal",
            "requires_human",
            "handoff_reason",
        ],
        "properties": {
            "intent": {"type": "string", "enum": INTENT_ENUM},
            "possible_intents": {
                "type": "array",
                "items": {"type": "string", "enum": INTENT_ENUM},
            },
            "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
            "extracted_data": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "customer_name",
                    "customer_phone",
                    "customer_email",
                    "booking_type",
                    "service_type",
                    "event_type",
                    "event_date",
                    "event_time",
                    "event_location",
                    "guest_count",
                    "selected_package_name",
                    "food_items",
                    "fulfillment_method",
                    "delivery_address",
                    "special_instructions",
                    "target_booking_reference",
                ],
                "properties": {
                    "customer_name": {"type": ["string", "null"]},
                    "customer_phone": {"type": ["string", "null"]},
                    "customer_email": {"type": ["string", "null"]},
                    "booking_type": {
                        "type": ["string", "null"],
                        "enum": ["EVENT", "FOOD_ORDER", None],
                    },
                    "service_type": {
                        "type": ["string", "null"],
                        "enum": [
                            "catering",
                            "food_trays",
                            "party_package",
                            "individual_food_order",
                            None,
                        ],
                    },
                    "event_type": {"type": ["string", "null"]},
                    "event_date": {"type": ["string", "null"]},
                    "event_time": {"type": ["string", "null"]},
                    "event_location": {"type": ["string", "null"]},
                    "guest_count": {"type": ["integer", "null"], "minimum": 1},
                    "selected_package_name": {"type": ["string", "null"]},
                    "food_items": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["item_name", "quantity"],
                            "properties": {
                                "item_name": {"type": "string"},
                                "quantity": {"type": ["integer", "null"], "minimum": 1},
                            },
                        },
                    },
                    "fulfillment_method": {
                        "type": ["string", "null"],
                        "enum": ["PICKUP", "DELIVERY", None],
                    },
                    "delivery_address": {"type": ["string", "null"]},
                    "special_instructions": {"type": ["string", "null"]},
                    "target_booking_reference": {"type": ["string", "null"]},
                },
            },
            "inferred_or_unverified": {
                "type": "object",
                "additionalProperties": False,
                "required": ["notes", "candidate_fields"],
                "properties": {
                    "notes": {"type": ["string", "null"]},
                    "candidate_fields": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["field", "raw_phrase", "reason_unverified"],
                            "properties": {
                                "field": {"type": "string"},
                                "raw_phrase": {"type": "string"},
                                "reason_unverified": {"type": "string"},
                            },
                        },
                    },
                },
            },
            "missing_fields": {
                "type": "array",
                "items": {
                    "type": "string",
                    "enum": [
                        "booking_type",
                        "service_type",
                        "event_type",
                        "event_date",
                        "event_time",
                        "event_location",
                        "guest_count",
                        "selected_package",
                        "food_items",
                        "item_quantities",
                        "fulfillment_method",
                        "delivery_address",
                        "customer_name",
                        "customer_phone",
                        "customer_email",
                        "explicit_confirmation",
                    ],
                },
            },
            "requires_clarification": {"type": "boolean"},
            "clarification_question": {"type": ["string", "null"]},
            "customer_confirmation_signal": {
                "type": "string",
                "enum": [
                    "NONE",
                    "CONFIRMED",
                    "REJECTED",
                    "CHANGE_REQUESTED",
                    "AMBIGUOUS",
                ],
            },
            "requires_human": {"type": "boolean"},
            "handoff_reason": {"type": ["string", "null"]},
        },
    }
