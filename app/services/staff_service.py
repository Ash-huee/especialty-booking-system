"""Deterministic staff workflow service (Phase 4C).

Handles staff review, booking approval (`PENDING` -> `CONFIRMED`),
cancellation (`-> CANCELLED`), completion (`-> COMPLETED`), delivery fee
confirmation on `DELIVERY` orders, and `human_handoff` conversation replies.
"""

from datetime import date, datetime, timezone
from decimal import Decimal

from app.models.booking import BookingCreateRequest, BookingItemInput, ValidationError
from app.models.conversation import SENDER_STAFF
from app.models.staff import (
    BOOKING_STATUS_TRANSITIONS,
    SUPPORTED_PAYMENT_STATUSES,
    StaffBookingActionResult,
    StaffConversationReplyResult,
    StaffCreateDeliveryBookingRequest,
    StaffDeliveryBookingResult,
    StaffNotFound,
    StaffValidationFailure,
)
from app.services import (
    booking_service,
    conversation_service,
    message_service,
    pricing_service,
)
from app.services.booking_service import (
    BookingHandoff,
    BookingSuccess,
    BookingValidationFailure,
)
from app.services.conversation_service import (
    StatusNotFound,
    StatusValidationFailure,
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_reviewer(reviewed_by: str) -> list[ValidationError]:
    if (reviewed_by or "").strip():
        return []
    return [
        ValidationError(
            field="reviewed_by",
            code="REQUIRED_REVIEWED_BY",
            message="Staff reviewer identifier is required.",
        )
    ]


def _validate_fee(delivery_fee: object) -> tuple[Decimal | None, list[ValidationError]]:
    try:
        fee = pricing_service.to_decimal(delivery_fee)
    except ValueError:
        return None, [
            ValidationError(
                field="delivery_fee",
                code="INVALID_DELIVERY_FEE",
                message="Delivery fee must be a valid non-negative number.",
            )
        ]
    if fee < 0:
        return None, [
            ValidationError(
                field="delivery_fee",
                code="INVALID_DELIVERY_FEE",
                message="Delivery fee cannot be negative.",
            )
        ]
    return pricing_service.money(fee), []


def list_bookings(
    booking_repo,
    *,
    status: str | None = None,
    booking_type: str | None = None,
    event_date: str | None = None,
    payment_status: str | None = None,
) -> list[dict]:
    """List bookings with optional filters."""
    clean_status = (status or "").strip().upper() or None
    clean_type = (booking_type or "").strip().upper() or None
    clean_date = (event_date or "").strip() or None
    clean_payment = (payment_status or "").strip().upper() or None
    return booking_repo.list_bookings(
        status=clean_status,
        booking_type=clean_type,
        event_date=clean_date,
        payment_status=clean_payment,
    )


def get_booking_detail(booking_id: str, booking_repo) -> dict | None:
    """Return booking + customer + booking_items, or None when missing."""
    booking = booking_repo.get_booking(booking_id)
    if booking is None:
        return None
    customer = booking_repo.get_customer(booking["customer_id"])
    items = booking_repo.list_booking_items(booking_id)
    return {
        "booking": booking,
        "customer": customer,
        "booking_items": items,
    }


def _transition_booking(
    booking_id: str,
    target_status: str,
    reviewed_by: str,
    staff_notes: str | None,
    booking_repo,
) -> StaffBookingActionResult | StaffValidationFailure | StaffNotFound:
    errors = _validate_reviewer(reviewed_by)
    if errors:
        return StaffValidationFailure(errors=errors)

    booking = booking_repo.get_booking(booking_id)
    if booking is None:
        return StaffNotFound(detail="Booking not found.")

    current = (booking.get("status") or "").strip().upper()
    allowed = BOOKING_STATUS_TRANSITIONS.get(current, set())
    if target_status not in allowed:
        return StaffValidationFailure(
            errors=[
                ValidationError(
                    field="status",
                    code="INVALID_BOOKING_TRANSITION",
                    message=f"Cannot move a booking from {current} to {target_status}.",
                )
            ]
        )

    if target_status == "CONFIRMED":
        if (
            booking.get("booking_type") == "FOOD_ORDER"
            and booking.get("fulfillment_method") == "DELIVERY"
            and booking.get("delivery_fee_status") != "CONFIRMED"
        ):
            return StaffValidationFailure(
                errors=[
                    ValidationError(
                        field="delivery_fee_status",
                        code="DELIVERY_FEE_REQUIRED",
                        message=(
                            "Delivery fee must be confirmed by staff before approving "
                            "a DELIVERY order."
                        ),
                    )
                ]
            )
        if booking.get("booking_type") == "EVENT" and booking.get("event_date"):
            parsed_date = date.fromisoformat(str(booking["event_date"]))
            max_events = booking_repo.get_max_events_per_day()
            active_count = booking_repo.count_active_events(parsed_date)
            if active_count > max_events:
                return StaffValidationFailure(
                    errors=[
                        ValidationError(
                            field="event_date",
                            code="EVENT_CAPACITY_REACHED",
                            message=(
                                "Especialty has exceeded its maximum number of events "
                                "for this date."
                            ),
                        )
                    ]
                )

    fields: dict = {
        "status": target_status,
        "reviewed_by": reviewed_by.strip(),
        "reviewed_at": _now_iso(),
    }
    if staff_notes is not None:
        fields["staff_notes"] = staff_notes.strip() or None
    updated = booking_repo.update_booking(booking_id, fields)
    return StaffBookingActionResult(booking=updated)


def approve_booking(
    booking_id: str, reviewed_by: str, staff_notes: str | None, booking_repo
) -> StaffBookingActionResult | StaffValidationFailure | StaffNotFound:
    """Transition a non-terminal booking to CONFIRMED (mandatory staff approval)."""
    return _transition_booking(
        booking_id, "CONFIRMED", reviewed_by, staff_notes, booking_repo
    )


def cancel_booking(
    booking_id: str, reviewed_by: str, staff_notes: str | None, booking_repo
) -> StaffBookingActionResult | StaffValidationFailure | StaffNotFound:
    """Transition a non-terminal booking to CANCELLED."""
    return _transition_booking(
        booking_id, "CANCELLED", reviewed_by, staff_notes, booking_repo
    )


def complete_booking(
    booking_id: str, reviewed_by: str, staff_notes: str | None, booking_repo
) -> StaffBookingActionResult | StaffValidationFailure | StaffNotFound:
    """Transition a CONFIRMED booking to COMPLETED."""
    return _transition_booking(
        booking_id, "COMPLETED", reviewed_by, staff_notes, booking_repo
    )


def confirm_delivery_fee(
    booking_id: str,
    delivery_fee: object,
    reviewed_by: str,
    staff_notes: str | None,
    booking_repo,
) -> StaffBookingActionResult | StaffValidationFailure | StaffNotFound:
    """Confirm delivery fee on a DELIVERY FOOD_ORDER and recompute total."""
    errors = _validate_reviewer(reviewed_by)
    fee, fee_errors = _validate_fee(delivery_fee)
    errors.extend(fee_errors)
    if errors:
        return StaffValidationFailure(errors=errors)

    booking = booking_repo.get_booking(booking_id)
    if booking is None:
        return StaffNotFound(detail="Booking not found.")

    if (
        booking.get("booking_type") != "FOOD_ORDER"
        or booking.get("fulfillment_method") != "DELIVERY"
    ):
        return StaffValidationFailure(
            errors=[
                ValidationError(
                    field="fulfillment_method",
                    code="INVALID_FULFILLMENT_METHOD",
                    message="Delivery fee applies only to DELIVERY food orders.",
                )
            ]
        )

    current = (booking.get("status") or "").strip().upper()
    if current in {"CANCELLED", "COMPLETED"}:
        return StaffValidationFailure(
            errors=[
                ValidationError(
                    field="status",
                    code="INVALID_BOOKING_TRANSITION",
                    message=f"Cannot update delivery fee when booking is {current}.",
                )
            ]
        )

    items = booking_repo.list_booking_items(booking_id)
    items_total = pricing_service.calculate_food_order_total(items)
    assert fee is not None
    new_total = pricing_service.money(items_total + fee)

    fields: dict = {
        "delivery_fee": str(fee),
        "delivery_fee_status": "CONFIRMED",
        "estimated_price": str(new_total),
        "reviewed_by": reviewed_by.strip(),
        "reviewed_at": _now_iso(),
    }
    if staff_notes is not None:
        fields["staff_notes"] = staff_notes.strip() or None
    updated = booking_repo.update_booking(booking_id, fields)
    return StaffBookingActionResult(booking=updated)


def update_payment_status(
    booking_id: str,
    payment_status: str,
    reviewed_by: str,
    staff_notes: str | None,
    booking_repo,
) -> StaffBookingActionResult | StaffValidationFailure | StaffNotFound:
    """Update a booking's payment_status (UNPAID, PENDING, PARTIAL, PAID, REFUNDED)."""
    errors = _validate_reviewer(reviewed_by)
    target = (payment_status or "").strip().upper()
    if target not in SUPPORTED_PAYMENT_STATUSES:
        errors.append(
            ValidationError(
                field="payment_status",
                code="INVALID_PAYMENT_STATUS",
                message=(
                    "Payment status must be one of: "
                    + ", ".join(sorted(SUPPORTED_PAYMENT_STATUSES))
                    + "."
                ),
            )
        )
    if errors:
        return StaffValidationFailure(errors=errors)

    booking = booking_repo.get_booking(booking_id)
    if booking is None:
        return StaffNotFound(detail="Booking not found.")

    if (booking.get("status") or "").upper() == "CANCELLED" and target == "PAID":
        return StaffValidationFailure(
            errors=[
                ValidationError(
                    field="payment_status",
                    code="INVALID_PAYMENT_TRANSITION",
                    message="Cannot mark a CANCELLED booking as PAID.",
                )
            ]
        )

    fields: dict = {
        "payment_status": target,
        "reviewed_by": reviewed_by.strip(),
        "reviewed_at": _now_iso(),
    }
    if staff_notes is not None:
        fields["staff_notes"] = staff_notes.strip() or None
    updated = booking_repo.update_booking(booking_id, fields)
    return StaffBookingActionResult(booking=updated)


def list_conversations(
    conversation_repo, *, status: str | None = None
) -> list[dict]:
    """List conversations filtered optionally by status (e.g. human_handoff)."""
    clean_status = (status or "").strip().lower() or None
    return conversation_repo.list_conversations(status=clean_status)


def reply_to_conversation(
    conversation_id: str,
    reviewed_by: str,
    message_text: str,
    new_status: str | None,
    conversation_repo,
) -> StaffConversationReplyResult | StaffValidationFailure | StaffNotFound:
    """Append a staff reply message and optionally update conversation status."""
    errors = _validate_reviewer(reviewed_by)
    errors.extend(message_service.validate_message_text(message_text))
    if errors:
        return StaffValidationFailure(errors=errors)

    conversation = conversation_repo.get_conversation(conversation_id)
    if conversation is None:
        return StaffNotFound(detail="Conversation not found.")

    clean_status = (new_status or "").strip().lower() or None
    if clean_status and clean_status != conversation.get("status"):
        outcome = conversation_service.change_conversation_status(
            conversation_id, clean_status, conversation_repo
        )
        if isinstance(outcome, StatusNotFound):
            return StaffNotFound(detail="Conversation not found.")
        if isinstance(outcome, StatusValidationFailure):
            return StaffValidationFailure(errors=outcome.errors)
        conversation = outcome.conversation

    stored_msg = message_service.store_message(
        conversation_id, SENDER_STAFF, message_text, conversation_repo
    )
    return StaffConversationReplyResult(
        conversation=conversation,
        message=stored_msg,
    )


def create_delivery_booking_from_draft(
    conversation_id: str,
    request: StaffCreateDeliveryBookingRequest,
    conversation_repo,
    booking_repo,
) -> StaffDeliveryBookingResult | StaffValidationFailure | StaffNotFound:
    """Finalize a DELIVERY FOOD_ORDER from a handoff conversation draft."""
    errors = _validate_reviewer(request.reviewed_by)
    fee, fee_errors = _validate_fee(request.delivery_fee)
    errors.extend(fee_errors)
    if errors:
        return StaffValidationFailure(errors=errors)

    conversation = conversation_repo.get_conversation(conversation_id)
    if conversation is None:
        return StaffNotFound(detail="Conversation not found.")

    draft = conversation_repo.get_draft(conversation_id)
    if draft is None:
        return StaffValidationFailure(
            errors=[
                ValidationError(
                    field="conversation_id",
                    code="NO_DELIVERY_DRAFT",
                    message="This conversation has no saved order draft.",
                )
            ]
        )
    if draft.get("created_booking_id"):
        return StaffValidationFailure(
            errors=[
                ValidationError(
                    field="created_booking_id",
                    code="BOOKING_ALREADY_CREATED",
                    message="A booking has already been created for this draft.",
                )
            ]
        )

    draft_data = dict(draft.get("draft_data") or {})
    if (
        draft.get("booking_type") != "FOOD_ORDER"
        or draft_data.get("fulfillment_method") != "DELIVERY"
    ):
        return StaffValidationFailure(
            errors=[
                ValidationError(
                    field="fulfillment_method",
                    code="NO_DELIVERY_DRAFT",
                    message="Draft is not a pending DELIVERY food order.",
                )
            ]
        )

    assert fee is not None
    booking_req = BookingCreateRequest(
        customer_name=draft_data.get("customer_name") or "",
        customer_phone=draft_data.get("customer_phone") or "",
        customer_email=draft_data.get("customer_email") or "",
        booking_type="FOOD_ORDER",
        service_type=draft_data.get("service_type") or "food_trays",
        fulfillment_method="DELIVERY",
        delivery_address=draft_data.get("delivery_address"),
        delivery_fee=fee,
        delivery_fee_status="CONFIRMED",
        special_requests=draft_data.get("special_instructions"),
        booking_items=[
            BookingItemInput(
                item_name=item["item_name"],
                quantity=int(item["quantity"]),
                unit_price=pricing_service.to_decimal(item["unit_price"]),
            )
            for item in (draft_data.get("food_items") or [])
        ],
    )
    result = booking_service.create_booking(
        booking_req, booking_repo, strict_contract=True
    )
    if isinstance(result, BookingValidationFailure):
        return StaffValidationFailure(errors=result.errors)
    if isinstance(result, BookingHandoff):
        return StaffValidationFailure(
            errors=[
                ValidationError(
                    field="booking",
                    code="BOOKING_HANDOFF",
                    message=result.message,
                )
            ]
        )

    assert isinstance(result, BookingSuccess)
    audit_fields: dict = {
        "reviewed_by": request.reviewed_by.strip(),
        "reviewed_at": _now_iso(),
    }
    if request.staff_notes is not None:
        audit_fields["staff_notes"] = request.staff_notes.strip() or None
    booking_repo.update_booking(result.booking_id, audit_fields)

    conversation_repo.upsert_draft(
        conversation_id,
        {
            "intent": draft.get("intent"),
            "booking_type": "FOOD_ORDER",
            "service_type": draft.get("service_type"),
            "draft_data": draft_data,
            "confirmation_status": "CONFIRMED",
            "shown_summary_hash": draft.get("shown_summary_hash"),
            "clarification_failures": draft.get("clarification_failures", 0),
            "created_booking_id": result.booking_id,
        },
    )

    clean_status = (request.new_conversation_status or "").strip().lower() or None
    if clean_status and clean_status != conversation.get("status"):
        outcome = conversation_service.change_conversation_status(
            conversation_id, clean_status, conversation_repo
        )
        if isinstance(outcome, StatusValidationFailure):
            return StaffValidationFailure(errors=outcome.errors)
        if not isinstance(outcome, StatusNotFound):
            conversation = outcome.conversation

    staff_text = (request.reply_message or "").strip() or (
        f"Delivery fee confirmed at {fee}. Your delivery order (reference "
        f"{result.booking_id}) has been created with status PENDING and total "
        f"{result.estimated_price} (awaiting final staff approval)."
    )
    stored_msg = message_service.store_message(
        conversation_id, SENDER_STAFF, staff_text, conversation_repo
    )

    return StaffDeliveryBookingResult(
        booking_id=result.booking_id,
        booking_status=result.booking_status,
        delivery_fee=str(fee),
        estimated_price=result.estimated_price or str(fee),
        conversation=conversation,
        message=stored_msg,
    )
