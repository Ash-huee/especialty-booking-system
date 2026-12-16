"""Phase 4B AI conversation orchestration (AI understands, backend decides).

Coordinates:
1. Input validation & Phase 3 customer/conversation/message persistence.
2. Loading backend draft state (`conversation_drafts`) + active DB catalog
   (`packages`, `menu_items`).
3. Gemini NLU extraction via `GeminiClient` (never trusted for state, prices,
   capacity, or approval).
4. Deterministic Python slot merging, validation, one-question-at-a-time
   prompting, exact-summary confirmation locking, and `BookingService`
   submission (`strict_contract=True`, always `PENDING` awaiting mandatory
   staff approval).
"""

from datetime import date, time
from decimal import Decimal
import hashlib
import json

from app.integrations.booking_repository import RepositoryError
from app.integrations.gemini_client import GeminiClientError
from app.models.ai_contract import AIContractResponse
from app.models.booking import BookingCreateRequest, BookingItemInput, ValidationError
from app.models.conversation import (
    AIConversationMessageResult,
    CHANNEL_FACEBOOK,
    ConversationError,
    ConversationValidationFailure,
    STATUS_HUMAN_HANDOFF,
)
from app.models.customer import is_valid_email, normalize_customer_data, validate_customer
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
from app.services.customer_service import (
    find_or_create_customer,
    find_or_create_facebook_customer,
)

MAX_CLARIFICATION_FAILURES = 3

EVENT_FIELD_QUESTIONS = {
    "event_type": "What type of event are you planning (for example, birthday, wedding, or corporate event)?",
    "event_date": "What date is your event? (Please share a specific date, e.g. YYYY-MM-DD.)",
    "event_time": "What time will the event start?",
    "event_location": "Where will the event take place?",
    "guest_count": "How many guests are you expecting?",
    "customer_name": "May I have your full name for the booking request?",
    "customer_phone": "What is the best phone number to reach you?",
    "customer_email": "What email address should we use for your booking request?",
}

FOOD_FIELD_QUESTIONS = {
    "food_items": "Which food items or trays would you like to order?",
    "item_quantities": "How many of each item would you like to order?",
    "fulfillment_method": "Would you prefer to pick up your order, or have it delivered?",
    "delivery_address": "What is the delivery address for your order?",
    "customer_name": "May I have your full name for the order?",
    "customer_phone": "What is the best phone number to reach you?",
    "customer_email": "What email address should we use for your order?",
}


def _material_hash(booking_type: str | None, draft_data: dict) -> str:
    """Compute a deterministic hash of material booking/order fields."""
    material = {
        "booking_type": booking_type,
        "service_type": draft_data.get("service_type"),
        "event_type": draft_data.get("event_type"),
        "event_date": draft_data.get("event_date"),
        "event_time": draft_data.get("event_time"),
        "event_location": draft_data.get("event_location"),
        "guest_count": draft_data.get("guest_count"),
        "package_id": draft_data.get("package_id"),
        "food_items": draft_data.get("food_items") or [],
        "fulfillment_method": draft_data.get("fulfillment_method"),
        "delivery_address": draft_data.get("delivery_address"),
        "customer_name": draft_data.get("customer_name"),
        "customer_phone": draft_data.get("customer_phone"),
        "customer_email": draft_data.get("customer_email"),
        "special_instructions": draft_data.get("special_instructions"),
    }
    encoded = json.dumps(material, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _parse_iso_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None


def _parse_iso_time(value: str | None) -> time | None:
    if not value:
        return None
    raw = value.strip()
    try:
        return time.fromisoformat(raw)
    except ValueError:
        return None


def _format_packages_list(packages: list[dict]) -> str:
    lines = []
    for pkg in packages:
        price = pricing_service.money(pricing_service.to_decimal(pkg["price_per_person"]))
        desc = f" — {pkg['description']}" if pkg.get("description") else ""
        lines.append(f"- {pkg['name']} ({price} per person){desc}")
    return "\n".join(lines)


def _format_menu_items_list(menu_items: list[dict]) -> str:
    lines = []
    for item in menu_items:
        price = pricing_service.money(pricing_service.to_decimal(item["unit_price"]))
        desc = f" — {item['description']}" if item.get("description") else ""
        lines.append(f"- {item['name']} ({price}){desc}")
    return "\n".join(lines)


def _compute_missing_fields(booking_type: str, draft_data: dict) -> list[str]:
    """Compute missing required fields in exact Phase 4A collection order."""
    missing: list[str] = []
    if booking_type == "EVENT":
        for key in (
            "event_type",
            "event_date",
            "event_time",
            "event_location",
            "guest_count",
            "customer_name",
            "customer_phone",
            "customer_email",
        ):
            val = draft_data.get(key)
            if val is None or (isinstance(val, str) and not val.strip()):
                missing.append(key)
        if not draft_data.get("package_id"):
            missing.append("selected_package")
    elif booking_type == "FOOD_ORDER":
        items = draft_data.get("food_items") or []
        if not items:
            missing.append("food_items")
        elif any(not item.get("quantity") or int(item["quantity"]) <= 0 for item in items):
            missing.append("item_quantities")
        fulfillment = draft_data.get("fulfillment_method")
        if not fulfillment:
            missing.append("fulfillment_method")
        elif fulfillment == "DELIVERY" and not (draft_data.get("delivery_address") or "").strip():
            missing.append("delivery_address")
        for key in ("customer_name", "customer_phone", "customer_email"):
            val = draft_data.get(key)
            if val is None or (isinstance(val, str) and not val.strip()):
                missing.append(key)
    return missing


def _build_summary(
    booking_type: str,
    draft_data: dict,
    estimated_price: Decimal,
) -> str:
    """Build the complete deterministic summary shown prior to confirmation."""
    if booking_type == "EVENT":
        lines = [
            "Here are your booking details:",
            f"- Event type: {draft_data['event_type']}",
            f"- Date: {draft_data['event_date']}",
            f"- Time: {draft_data['event_time']}",
            f"- Location: {draft_data['event_location']}",
            f"- Guests: {draft_data['guest_count']}",
            f"- Package: {draft_data['selected_package_name']}",
            f"- Estimated price: {estimated_price}",
            f"- Name: {draft_data['customer_name']}",
            f"- Phone: {draft_data['customer_phone']}",
            f"- Email: {draft_data['customer_email']}",
        ]
    else:
        item_lines = ", ".join(
            f"{item['quantity']} x {item['item_name']} (@ {item['unit_price']})"
            for item in draft_data.get("food_items") or []
        )
        lines = [
            "Here are your order details:",
            f"- Items: {item_lines}",
            f"- Fulfillment: {draft_data['fulfillment_method']}",
            f"- Estimated item total: {estimated_price}",
            f"- Name: {draft_data['customer_name']}",
            f"- Phone: {draft_data['customer_phone']}",
            f"- Email: {draft_data['customer_email']}",
        ]
    if draft_data.get("special_instructions"):
        lines.append(f"- Special instructions: {draft_data['special_instructions']}")
    lines.append(
        "Are all these details correct? Would you like me to submit your booking request?"
    )
    return "\n".join(lines)


def _persist_and_reply(
    *,
    conversation_id: str,
    customer_id: str,
    customer_message_id: str,
    reply_text: str,
    intent: str,
    conversation_status: str,
    confirmation_status: str,
    missing_fields: list[str],
    requires_human: bool,
    handoff_reason: str | None,
    created_new_conversation: bool,
    created_new_customer: bool,
    conversation_repo,
    created_booking_id: str | None = None,
    booking_status: str | None = None,
    estimated_price: str | None = None,
) -> AIConversationMessageResult:
    assistant_row = message_service.store_assistant_message(
        conversation_id, reply_text, conversation_repo
    )
    return AIConversationMessageResult(
        status="human_handoff" if requires_human else "success",
        conversation_id=conversation_id,
        customer_id=customer_id,
        customer_message_id=customer_message_id,
        assistant_message_id=assistant_row["id"],
        reply=reply_text,
        intent=intent,
        conversation_status=conversation_status,
        confirmation_status=confirmation_status,
        created_booking_id=created_booking_id,
        booking_status=booking_status,
        estimated_price=estimated_price,
        missing_fields=missing_fields,
        requires_human=requires_human,
        handoff_reason=handoff_reason,
        created_new_conversation=created_new_conversation,
        created_new_customer=created_new_customer,
    )


def _escalate_to_human(
    *,
    conversation_id: str,
    customer_id: str,
    customer_message_id: str,
    intent: str,
    handoff_reason: str,
    reply_text: str,
    draft_payload: dict,
    created_new_conversation: bool,
    created_new_customer: bool,
    conversation_repo,
) -> AIConversationMessageResult:
    conversation_service.change_conversation_status(
        conversation_id, STATUS_HUMAN_HANDOFF, conversation_repo
    )
    conversation_repo.upsert_draft(conversation_id, draft_payload)
    return _persist_and_reply(
        conversation_id=conversation_id,
        customer_id=customer_id,
        customer_message_id=customer_message_id,
        reply_text=reply_text,
        intent=intent,
        conversation_status=STATUS_HUMAN_HANDOFF,
        confirmation_status=draft_payload.get("confirmation_status", "NONE"),
        missing_fields=[],
        requires_human=True,
        handoff_reason=handoff_reason,
        created_new_conversation=created_new_conversation,
        created_new_customer=created_new_customer,
        conversation_repo=conversation_repo,
    )


def handle_ai_message(
    *,
    customer_name: str,
    customer_phone: str,
    customer_email: str | None,
    channel: str,
    message_text: str,
    conversation_repo,
    booking_repo,
    gemini_client,
) -> AIConversationMessageResult | ConversationValidationFailure | ConversationError:
    """Process one local-test customer message through Gemini NLU and Python gates."""
    # -- 1. Validate request (email MAY be omitted before booking submission) ---
    customer = normalize_customer_data(customer_name, customer_phone, customer_email)
    errors: list[ValidationError] = validate_customer(customer, require_email=False)
    errors.extend(conversation_service.validate_channel(channel))
    errors.extend(message_service.validate_message_text(message_text))
    if errors:
        return ConversationValidationFailure(errors=errors)

    clean_channel = conversation_service.normalize_channel(channel)

    try:
        customer_row, created_new_customer = find_or_create_customer(
            customer, conversation_repo
        )
        if customer.email and not customer_row.get("email"):
            customer_row = conversation_repo.update_customer_email(
                customer_row["id"], customer.email
            )
        return _process_customer_turn(
            customer_row=customer_row,
            created_new_customer=created_new_customer,
            channel=clean_channel,
            message_text=message_text,
            conversation_repo=conversation_repo,
            booking_repo=booking_repo,
            gemini_client=gemini_client,
        )
    except RepositoryError:
        return ConversationError()


def handle_facebook_message(
    *,
    facebook_id: str,
    message_text: str,
    conversation_repo,
    booking_repo,
    gemini_client,
    customer_name: str | None = None,
) -> AIConversationMessageResult | ConversationValidationFailure | ConversationError:
    """Process one verified Facebook Messenger message via facebook_id (PSID)."""
    errors = message_service.validate_message_text(message_text)
    if not (facebook_id or "").strip():
        errors.append(
            ValidationError(
                field="facebook_id",
                code="REQUIRED_FACEBOOK_ID",
                message="Facebook sender ID is required.",
            )
        )
    if errors:
        return ConversationValidationFailure(errors=errors)

    try:
        customer_row, created_new_customer = find_or_create_facebook_customer(
            facebook_id, conversation_repo, name=customer_name
        )
        return _process_customer_turn(
            customer_row=customer_row,
            created_new_customer=created_new_customer,
            channel=CHANNEL_FACEBOOK,
            message_text=message_text,
            conversation_repo=conversation_repo,
            booking_repo=booking_repo,
            gemini_client=gemini_client,
        )
    except RepositoryError:
        return ConversationError()


def handle_facebook_unsupported_attachment(
    *,
    facebook_id: str,
    conversation_repo,
) -> AIConversationMessageResult | ConversationError:
    """Politely respond when a Messenger user sends media/attachments without text."""
    try:
        customer_row, created_new_customer = find_or_create_facebook_customer(
            facebook_id, conversation_repo
        )
        conversation, created_new_conversation = (
            conversation_service.find_or_open_conversation(
                customer_row["id"], CHANNEL_FACEBOOK, conversation_repo
            )
        )
        customer_msg_row = message_service.store_customer_message(
            conversation["id"],
            "[Customer sent an attachment without text]",
            conversation_repo,
        )
        return _persist_and_reply(
            conversation_id=conversation["id"],
            customer_id=customer_row["id"],
            customer_message_id=customer_msg_row["id"],
            reply_text=(
                "I can currently read text messages only. Please type your "
                "request, or let me know if you would like to speak with a staff member."
            ),
            intent="UNKNOWN",
            conversation_status=conversation.get("status", "active"),
            confirmation_status="NONE",
            missing_fields=[],
            requires_human=False,
            handoff_reason=None,
            created_new_conversation=created_new_conversation,
            created_new_customer=created_new_customer,
            conversation_repo=conversation_repo,
        )
    except RepositoryError:
        return ConversationError()


def _process_customer_turn(
    *,
    customer_row: dict,
    created_new_customer: bool,
    channel: str,
    message_text: str,
    conversation_repo,
    booking_repo,
    gemini_client,
) -> AIConversationMessageResult | ConversationError:
    """Shared channel-agnostic AI orchestration (local_test and facebook)."""
    try:
        # -- 2. Persist conversation and customer message -----------------------
        conversation, created_new_conversation = (
            conversation_service.find_or_open_conversation(
                customer_row["id"], channel, conversation_repo
            )
        )
        conversation_id = conversation["id"]
        customer_msg_row = message_service.store_customer_message(
            conversation_id, message_text, conversation_repo
        )
        customer_msg_id = customer_msg_row["id"]

        history = message_service.get_history(conversation_id, conversation_repo)
        draft = conversation_repo.get_draft(conversation_id) or {}
        draft_data: dict = dict(draft.get("draft_data") or {})
        if customer_row.get("name") and not draft_data.get("customer_name"):
            draft_data["customer_name"] = customer_row.get("name")
        if customer_row.get("phone") and not draft_data.get("customer_phone"):
            draft_data["customer_phone"] = customer_row.get("phone")
        if customer_row.get("email") and not draft_data.get("customer_email"):
            draft_data["customer_email"] = customer_row.get("email")

        # Prevent duplicate booking submission from an already-submitted draft.
        if draft.get("created_booking_id"):
            reply = (
                f"Your booking request (reference {draft['created_booking_id']}) has "
                "already been submitted with status PENDING and is awaiting mandatory "
                "staff approval. If you need to make a change or start a new request, "
                "please let our staff know."
            )
            return _persist_and_reply(
                conversation_id=conversation_id,
                customer_id=customer_row["id"],
                customer_message_id=customer_msg_id,
                reply_text=reply,
                intent=draft.get("intent") or "GENERAL_INQUIRY",
                conversation_status=conversation.get("status", "active"),
                confirmation_status=draft.get("confirmation_status", "CONFIRMED"),
                missing_fields=[],
                requires_human=False,
                handoff_reason=None,
                created_new_conversation=created_new_conversation,
                created_new_customer=created_new_customer,
                conversation_repo=conversation_repo,
                created_booking_id=draft["created_booking_id"],
                booking_status="PENDING",
            )

        packages = booking_repo.list_active_packages()
        menu_items = booking_repo.list_active_menu_items()

        # -- 3. Gemini NLU extraction ------------------------------------------
        try:
            ai_resp: AIContractResponse = gemini_client.analyze_message(
                latest_message=message_text,
                history=history,
                draft_state=draft,
                customer=customer_row,
                packages=packages,
                menu_items=menu_items,
            )
        except GeminiClientError:
            reason = "Gemini NLU service unavailable or returned invalid structured output."
            draft_payload = {
                "intent": draft.get("intent"),
                "booking_type": draft.get("booking_type"),
                "service_type": draft.get("service_type"),
                "draft_data": draft_data,
                "confirmation_status": draft.get("confirmation_status", "NONE"),
                "shown_summary_hash": draft.get("shown_summary_hash"),
                "clarification_failures": draft.get("clarification_failures", 0),
                "created_booking_id": None,
            }
            return _escalate_to_human(
                conversation_id=conversation_id,
                customer_id=customer_row["id"],
                customer_message_id=customer_msg_id,
                intent="HUMAN_HANDOFF",
                handoff_reason=reason,
                reply_text=(
                    "I want to make sure we handle your request accurately. "
                    "I am connecting you with a staff member who will assist you shortly."
                ),
                draft_payload=draft_payload,
                created_new_conversation=created_new_conversation,
                created_new_customer=created_new_customer,
                conversation_repo=conversation_repo,
            )

        current_booking_type = draft.get("booking_type")
        current_service_type = draft.get("service_type")
        confirmation_status = draft.get("confirmation_status", "NONE")
        shown_summary_hash = draft.get("shown_summary_hash")
        clarification_failures = int(draft.get("clarification_failures") or 0)

        # -- 4. Immediate human handoff triggers (Section 13) ------------------
        if ai_resp.requires_human or ai_resp.intent in {
            "HUMAN_HANDOFF",
            "MODIFY_REQUEST",
            "CANCEL_REQUEST",
        }:
            reason = (
                (ai_resp.handoff_reason or "").strip()
                or f"Intent {ai_resp.intent} requires human staff review."
            )
            draft_payload = {
                "intent": ai_resp.intent,
                "booking_type": current_booking_type,
                "service_type": current_service_type,
                "draft_data": draft_data,
                "confirmation_status": confirmation_status,
                "shown_summary_hash": shown_summary_hash,
                "clarification_failures": clarification_failures,
                "created_booking_id": None,
            }
            return _escalate_to_human(
                conversation_id=conversation_id,
                customer_id=customer_row["id"],
                customer_message_id=customer_msg_id,
                intent=ai_resp.intent,
                handoff_reason=reason,
                reply_text=(
                    "I am forwarding your request to our staff for personal assistance. "
                    "A team member will follow up with you shortly."
                ),
                draft_payload=draft_payload,
                created_new_conversation=created_new_conversation,
                created_new_customer=created_new_customer,
                conversation_repo=conversation_repo,
            )

        # -- 5. Catalog / greeting / unknown handling --------------------------
        if ai_resp.intent == "ASK_PACKAGES" and not current_booking_type:
            if not packages:
                draft_payload = {
                    "intent": "ASK_PACKAGES",
                    "booking_type": None,
                    "service_type": None,
                    "draft_data": draft_data,
                    "confirmation_status": "NONE",
                    "shown_summary_hash": None,
                    "clarification_failures": clarification_failures,
                    "created_booking_id": None,
                }
                return _escalate_to_human(
                    conversation_id=conversation_id,
                    customer_id=customer_row["id"],
                    customer_message_id=customer_msg_id,
                    intent="ASK_PACKAGES",
                    handoff_reason="No active catering packages are available in the database.",
                    reply_text=(
                        "Our catering package list is currently being updated. "
                        "I am connecting you with our staff to share available options."
                    ),
                    draft_payload=draft_payload,
                    created_new_conversation=created_new_conversation,
                    created_new_customer=created_new_customer,
                    conversation_repo=conversation_repo,
                )
            reply = (
                "Here are our available catering packages:\n"
                f"{_format_packages_list(packages)}\n"
                "Would you like to book an event?"
            )
            conversation_repo.upsert_draft(
                conversation_id,
                {
                    "intent": "ASK_PACKAGES",
                    "booking_type": None,
                    "service_type": None,
                    "draft_data": draft_data,
                    "confirmation_status": "NONE",
                    "shown_summary_hash": None,
                    "clarification_failures": 0,
                    "created_booking_id": None,
                },
            )
            return _persist_and_reply(
                conversation_id=conversation_id,
                customer_id=customer_row["id"],
                customer_message_id=customer_msg_id,
                reply_text=reply,
                intent="ASK_PACKAGES",
                conversation_status="active",
                confirmation_status="NONE",
                missing_fields=[],
                requires_human=False,
                handoff_reason=None,
                created_new_conversation=created_new_conversation,
                created_new_customer=created_new_customer,
                conversation_repo=conversation_repo,
            )

        if ai_resp.intent == "ASK_FOOD_ITEMS" and not current_booking_type:
            if not menu_items:
                draft_payload = {
                    "intent": "ASK_FOOD_ITEMS",
                    "booking_type": None,
                    "service_type": None,
                    "draft_data": draft_data,
                    "confirmation_status": "NONE",
                    "shown_summary_hash": None,
                    "clarification_failures": clarification_failures,
                    "created_booking_id": None,
                }
                return _escalate_to_human(
                    conversation_id=conversation_id,
                    customer_id=customer_row["id"],
                    customer_message_id=customer_msg_id,
                    intent="ASK_FOOD_ITEMS",
                    handoff_reason="No active menu items are available in the database.",
                    reply_text=(
                        "Our food menu list is currently being updated. "
                        "I am connecting you with our staff to assist with your order."
                    ),
                    draft_payload=draft_payload,
                    created_new_conversation=created_new_conversation,
                    created_new_customer=created_new_customer,
                    conversation_repo=conversation_repo,
                )
            reply = (
                "Here are our available food items:\n"
                f"{_format_menu_items_list(menu_items)}\n"
                "Would you like to place a food order?"
            )
            conversation_repo.upsert_draft(
                conversation_id,
                {
                    "intent": "ASK_FOOD_ITEMS",
                    "booking_type": None,
                    "service_type": None,
                    "draft_data": draft_data,
                    "confirmation_status": "NONE",
                    "shown_summary_hash": None,
                    "clarification_failures": 0,
                    "created_booking_id": None,
                },
            )
            return _persist_and_reply(
                conversation_id=conversation_id,
                customer_id=customer_row["id"],
                customer_message_id=customer_msg_id,
                reply_text=reply,
                intent="ASK_FOOD_ITEMS",
                conversation_status="active",
                confirmation_status="NONE",
                missing_fields=[],
                requires_human=False,
                handoff_reason=None,
                created_new_conversation=created_new_conversation,
                created_new_customer=created_new_customer,
                conversation_repo=conversation_repo,
            )

        if ai_resp.intent == "GREETING" and not current_booking_type:
            reply = (
                "Hello! Welcome to Especialty. I can help you with catering and "
                "event bookings, food tray or individual food orders, and package "
                "or menu inquiries. How can I help you today?"
            )
            conversation_repo.upsert_draft(
                conversation_id,
                {
                    "intent": "GREETING",
                    "booking_type": None,
                    "service_type": None,
                    "draft_data": draft_data,
                    "confirmation_status": "NONE",
                    "shown_summary_hash": None,
                    "clarification_failures": 0,
                    "created_booking_id": None,
                },
            )
            return _persist_and_reply(
                conversation_id=conversation_id,
                customer_id=customer_row["id"],
                customer_message_id=customer_msg_id,
                reply_text=reply,
                intent="GREETING",
                conversation_status="active",
                confirmation_status="NONE",
                missing_fields=[],
                requires_human=False,
                handoff_reason=None,
                created_new_conversation=created_new_conversation,
                created_new_customer=created_new_customer,
                conversation_repo=conversation_repo,
            )

        if ai_resp.intent == "UNKNOWN" and not current_booking_type:
            clarification_failures += 1
            if clarification_failures >= MAX_CLARIFICATION_FAILURES:
                draft_payload = {
                    "intent": "UNKNOWN",
                    "booking_type": None,
                    "service_type": None,
                    "draft_data": draft_data,
                    "confirmation_status": "NONE",
                    "shown_summary_hash": None,
                    "clarification_failures": clarification_failures,
                    "created_booking_id": None,
                }
                return _escalate_to_human(
                    conversation_id=conversation_id,
                    customer_id=customer_row["id"],
                    customer_message_id=customer_msg_id,
                    intent="UNKNOWN",
                    handoff_reason="Repeated clarification failures on ambiguous customer messages.",
                    reply_text=(
                        "I want to make sure I understand your request correctly. "
                        "I am connecting you with a staff member who can help directly."
                    ),
                    draft_payload=draft_payload,
                    created_new_conversation=created_new_conversation,
                    created_new_customer=created_new_customer,
                    conversation_repo=conversation_repo,
                )
            question = (
                (ai_resp.clarification_question or "").strip()
                or "Sure! Are you planning an event with catering, or would you like to order food?"
            )
            conversation_repo.upsert_draft(
                conversation_id,
                {
                    "intent": "UNKNOWN",
                    "booking_type": None,
                    "service_type": None,
                    "draft_data": draft_data,
                    "confirmation_status": "NONE",
                    "shown_summary_hash": None,
                    "clarification_failures": clarification_failures,
                    "created_booking_id": None,
                },
            )
            return _persist_and_reply(
                conversation_id=conversation_id,
                customer_id=customer_row["id"],
                customer_message_id=customer_msg_id,
                reply_text=question,
                intent="UNKNOWN",
                conversation_status="active",
                confirmation_status="NONE",
                missing_fields=["booking_type"],
                requires_human=False,
                handoff_reason=None,
                created_new_conversation=created_new_conversation,
                created_new_customer=created_new_customer,
                conversation_repo=conversation_repo,
            )

        if ai_resp.intent == "GENERAL_INQUIRY" and not current_booking_type:
            question = (
                (ai_resp.clarification_question or "").strip()
                or "I can help with event catering bookings, food orders, and package or menu questions. Could you share a bit more about what you need?"
            )
            conversation_repo.upsert_draft(
                conversation_id,
                {
                    "intent": "GENERAL_INQUIRY",
                    "booking_type": None,
                    "service_type": None,
                    "draft_data": draft_data,
                    "confirmation_status": "NONE",
                    "shown_summary_hash": None,
                    "clarification_failures": 0,
                    "created_booking_id": None,
                },
            )
            return _persist_and_reply(
                conversation_id=conversation_id,
                customer_id=customer_row["id"],
                customer_message_id=customer_msg_id,
                reply_text=question,
                intent="GENERAL_INQUIRY",
                conversation_status="active",
                confirmation_status="NONE",
                missing_fields=[],
                requires_human=False,
                handoff_reason=None,
                created_new_conversation=created_new_conversation,
                created_new_customer=created_new_customer,
                conversation_repo=conversation_repo,
            )

        # -- 6. Determine / preserve booking_type & merge validated fields ----
        booking_type = current_booking_type
        if not booking_type:
            if ai_resp.extracted_data.booking_type in {"EVENT", "FOOD_ORDER"}:
                booking_type = ai_resp.extracted_data.booking_type
            elif ai_resp.intent == "BOOK_EVENT":
                booking_type = "EVENT"
            elif ai_resp.intent == "ORDER_FOOD":
                booking_type = "FOOD_ORDER"

        if not booking_type:
            question = (
                (ai_resp.clarification_question or "").strip()
                or "Are you planning an event with catering, or would you like to place a food order?"
            )
            conversation_repo.upsert_draft(
                conversation_id,
                {
                    "intent": ai_resp.intent,
                    "booking_type": None,
                    "service_type": None,
                    "draft_data": draft_data,
                    "confirmation_status": "NONE",
                    "shown_summary_hash": None,
                    "clarification_failures": clarification_failures + 1,
                    "created_booking_id": None,
                },
            )
            return _persist_and_reply(
                conversation_id=conversation_id,
                customer_id=customer_row["id"],
                customer_message_id=customer_msg_id,
                reply_text=question,
                intent=ai_resp.intent,
                conversation_status="active",
                confirmation_status="NONE",
                missing_fields=["booking_type"],
                requires_human=False,
                handoff_reason=None,
                created_new_conversation=created_new_conversation,
                created_new_customer=created_new_customer,
                conversation_repo=conversation_repo,
            )

        before_hash = _material_hash(current_booking_type, draft_data)
        ext = ai_resp.extracted_data
        validation_notice: str | None = None

        # Merge customer contact updates (email strictly validated in Python).
        contact_updates: dict = {}
        if ext.customer_name and ext.customer_name.strip():
            clean_name = ext.customer_name.strip()
            draft_data["customer_name"] = clean_name
            if not customer_row.get("name"):
                contact_updates["name"] = clean_name
        if ext.customer_phone and ext.customer_phone.strip():
            clean_phone = ext.customer_phone.strip()
            draft_data["customer_phone"] = clean_phone
            if not customer_row.get("phone"):
                contact_updates["phone"] = clean_phone
        if ext.customer_email is not None and ext.customer_email.strip():
            candidate_email = ext.customer_email.strip()
            if is_valid_email(candidate_email):
                draft_data["customer_email"] = candidate_email
                if not customer_row.get("email"):
                    contact_updates["email"] = candidate_email
            else:
                validation_notice = (
                    "That email address format looks invalid. "
                    "Please provide a valid email address (for example, name@example.com)."
                )
        if contact_updates:
            customer_row = conversation_repo.update_customer_contact(
                customer_row["id"], contact_updates
            )

        if ext.special_instructions and ext.special_instructions.strip():
            draft_data["special_instructions"] = ext.special_instructions.strip()

        if booking_type == "EVENT":
            service_type = current_service_type or (
                ext.service_type
                if ext.service_type in {"catering", "party_package"}
                else "catering"
            )
            draft_data["service_type"] = service_type

            if ext.event_type and ext.event_type.strip():
                draft_data["event_type"] = ext.event_type.strip()

            if ext.event_date is not None and ext.event_date.strip():
                parsed_date = _parse_iso_date(ext.event_date)
                if parsed_date is None:
                    validation_notice = (
                        "Please provide an exact event date in YYYY-MM-DD format "
                        "(for example, 2026-12-20)."
                    )
                else:
                    max_events = booking_repo.get_max_events_per_day()
                    active_count = booking_repo.count_active_events(parsed_date)
                    if active_count >= max_events:
                        validation_notice = (
                            f"Sorry, {parsed_date.isoformat()} has already reached our "
                            f"maximum of {max_events} events per day. Please choose "
                            "another event date."
                        )
                    else:
                        draft_data["event_date"] = parsed_date.isoformat()

            if ext.event_time is not None and ext.event_time.strip():
                parsed_time = _parse_iso_time(ext.event_time)
                if parsed_time is None:
                    validation_notice = (
                        "Please provide the event start time (for example, 18:00)."
                    )
                else:
                    draft_data["event_time"] = parsed_time.isoformat()

            if ext.event_location and ext.event_location.strip():
                draft_data["event_location"] = ext.event_location.strip()

            if ext.guest_count is not None:
                if ext.guest_count > 0:
                    draft_data["guest_count"] = int(ext.guest_count)
                else:
                    validation_notice = "Guest count must be greater than zero."

            if ext.selected_package_name and ext.selected_package_name.strip():
                pkg = booking_repo.get_package_by_name(ext.selected_package_name)
                if pkg is None or not pkg.get("is_active", False):
                    if not packages:
                        draft_payload = {
                            "intent": ai_resp.intent,
                            "booking_type": booking_type,
                            "service_type": service_type,
                            "draft_data": draft_data,
                            "confirmation_status": "NONE",
                            "shown_summary_hash": None,
                            "clarification_failures": clarification_failures,
                            "created_booking_id": None,
                        }
                        return _escalate_to_human(
                            conversation_id=conversation_id,
                            customer_id=customer_row["id"],
                            customer_message_id=customer_msg_id,
                            intent=ai_resp.intent,
                            handoff_reason="No active packages available for EVENT package selection.",
                            reply_text=(
                                "I could not find an active package for your selection right now. "
                                "I am connecting you with our staff to help finalize your package."
                            ),
                            draft_payload=draft_payload,
                            created_new_conversation=created_new_conversation,
                            created_new_customer=created_new_customer,
                            conversation_repo=conversation_repo,
                        )
                    validation_notice = (
                        f"I couldn't find an active package named '{ext.selected_package_name.strip()}'. "
                        "Please choose one of our available packages:\n"
                        f"{_format_packages_list(packages)}"
                    )
                else:
                    draft_data["package_id"] = pkg["id"]
                    draft_data["selected_package_name"] = pkg["name"]

        else:  # FOOD_ORDER
            service_type = current_service_type or (
                ext.service_type
                if ext.service_type in {"food_trays", "individual_food_order"}
                else "food_trays"
            )
            if ext.food_items:
                resolved_items: list[dict] = []
                unknown_names: list[str] = []
                for req_item in ext.food_items:
                    db_item = booking_repo.find_menu_item_by_name(req_item.item_name)
                    if db_item is None or not db_item.get("is_active", False):
                        unknown_names.append(req_item.item_name)
                    else:
                        unit = pricing_service.money(
                            pricing_service.to_decimal(db_item["unit_price"])
                        )
                        resolved_items.append(
                            {
                                "menu_item_id": db_item["id"],
                                "item_name": db_item["name"],
                                "quantity": req_item.quantity,
                                "unit_price": str(unit),
                                "category": db_item.get("category"),
                            }
                        )
                if unknown_names:
                    if not menu_items:
                        draft_payload = {
                            "intent": ai_resp.intent,
                            "booking_type": booking_type,
                            "service_type": service_type,
                            "draft_data": draft_data,
                            "confirmation_status": "NONE",
                            "shown_summary_hash": None,
                            "clarification_failures": clarification_failures,
                            "created_booking_id": None,
                        }
                        return _escalate_to_human(
                            conversation_id=conversation_id,
                            customer_id=customer_row["id"],
                            customer_message_id=customer_msg_id,
                            intent=ai_resp.intent,
                            handoff_reason="Menu items catalog is empty; cannot price requested food items.",
                            reply_text=(
                                "I am connecting you with our staff to confirm availability and pricing "
                                "for those items."
                            ),
                            draft_payload=draft_payload,
                            created_new_conversation=created_new_conversation,
                            created_new_customer=created_new_customer,
                            conversation_repo=conversation_repo,
                        )
                    validation_notice = (
                        f"I couldn't match {', '.join(unknown_names)} to our menu. "
                        "Please select from our available items:\n"
                        f"{_format_menu_items_list(menu_items)}"
                    )
                elif resolved_items:
                    draft_data["food_items"] = resolved_items
                    categories = {item.get("category") for item in resolved_items}
                    if categories == {"individual_meal"}:
                        service_type = "individual_food_order"
                    else:
                        service_type = "food_trays"

            draft_data["service_type"] = service_type

            if ext.fulfillment_method in {"PICKUP", "DELIVERY"}:
                draft_data["fulfillment_method"] = ext.fulfillment_method
                if ext.fulfillment_method == "PICKUP":
                    draft_data["delivery_address"] = None

            if ext.delivery_address and ext.delivery_address.strip():
                draft_data["delivery_address"] = ext.delivery_address.strip()

        after_hash = _material_hash(booking_type, draft_data)

        # -- 7. Invalidate confirmation if material details changed ------------
        if confirmation_status in {"AWAITING_CONFIRMATION", "CONFIRMED"} and (
            after_hash != before_hash
            or ai_resp.customer_confirmation_signal == "CHANGE_REQUESTED"
        ):
            confirmation_status = "NONE"
            shown_summary_hash = None

        # -- 8. If validation notice exists, ask for correction ----------------
        missing = _compute_missing_fields(booking_type, draft_data)
        if validation_notice:
            conversation_repo.upsert_draft(
                conversation_id,
                {
                    "intent": ai_resp.intent,
                    "booking_type": booking_type,
                    "service_type": service_type,
                    "draft_data": draft_data,
                    "confirmation_status": confirmation_status,
                    "shown_summary_hash": shown_summary_hash,
                    "clarification_failures": 0,
                    "created_booking_id": None,
                },
            )
            return _persist_and_reply(
                conversation_id=conversation_id,
                customer_id=customer_row["id"],
                customer_message_id=customer_msg_id,
                reply_text=validation_notice,
                intent=ai_resp.intent,
                conversation_status="active",
                confirmation_status=confirmation_status,
                missing_fields=missing,
                requires_human=False,
                handoff_reason=None,
                created_new_conversation=created_new_conversation,
                created_new_customer=created_new_customer,
                conversation_repo=conversation_repo,
            )

        # -- 9. One-question-at-a-time missing field collection ----------------
        if missing:
            next_field = missing[0]
            if booking_type == "EVENT" and next_field == "selected_package":
                if not packages:
                    draft_payload = {
                        "intent": ai_resp.intent,
                        "booking_type": booking_type,
                        "service_type": service_type,
                        "draft_data": draft_data,
                        "confirmation_status": "NONE",
                        "shown_summary_hash": None,
                        "clarification_failures": 0,
                        "created_booking_id": None,
                    }
                    return _escalate_to_human(
                        conversation_id=conversation_id,
                        customer_id=customer_row["id"],
                        customer_message_id=customer_msg_id,
                        intent=ai_resp.intent,
                        handoff_reason="No active catering packages available to present to customer.",
                        reply_text=(
                            "Thank you for sharing your event details! Our package list is "
                            "currently being updated, so I am connecting you with a staff "
                            "member to share options and pricing."
                        ),
                        draft_payload=draft_payload,
                        created_new_conversation=created_new_conversation,
                        created_new_customer=created_new_customer,
                        conversation_repo=conversation_repo,
                    )
                question = (
                    "Here are our available catering packages:\n"
                    f"{_format_packages_list(packages)}\n"
                    "Which package would you like to select?"
                )
            elif booking_type == "EVENT":
                question = EVENT_FIELD_QUESTIONS[next_field]
            else:
                question = FOOD_FIELD_QUESTIONS[next_field]

            conversation_repo.upsert_draft(
                conversation_id,
                {
                    "intent": ai_resp.intent,
                    "booking_type": booking_type,
                    "service_type": service_type,
                    "draft_data": draft_data,
                    "confirmation_status": "NONE",
                    "shown_summary_hash": None,
                    "clarification_failures": 0,
                    "created_booking_id": None,
                },
            )
            return _persist_and_reply(
                conversation_id=conversation_id,
                customer_id=customer_row["id"],
                customer_message_id=customer_msg_id,
                reply_text=question,
                intent=ai_resp.intent,
                conversation_status="active",
                confirmation_status="NONE",
                missing_fields=missing,
                requires_human=False,
                handoff_reason=None,
                created_new_conversation=created_new_conversation,
                created_new_customer=created_new_customer,
                conversation_repo=conversation_repo,
            )

        # -- 10. DELIVERY fee requires staff confirmation -> human_handoff -----
        if (
            booking_type == "FOOD_ORDER"
            and draft_data.get("fulfillment_method") == "DELIVERY"
        ):
            reason = (
                "Delivery food order requires staff to determine and confirm the "
                "delivery fee before final order confirmation."
            )
            draft_payload = {
                "intent": ai_resp.intent,
                "booking_type": booking_type,
                "service_type": service_type,
                "draft_data": draft_data,
                "confirmation_status": "NONE",
                "shown_summary_hash": None,
                "clarification_failures": 0,
                "created_booking_id": None,
            }
            return _escalate_to_human(
                conversation_id=conversation_id,
                customer_id=customer_row["id"],
                customer_message_id=customer_msg_id,
                intent=ai_resp.intent,
                handoff_reason=reason,
                reply_text=(
                    "Thank you! Because this order is for delivery to "
                    f"{draft_data['delivery_address']}, a staff member needs to confirm "
                    "the delivery fee with you before we submit the final order. "
                    "I am connecting you with our team now."
                ),
                draft_payload=draft_payload,
                created_new_conversation=created_new_conversation,
                created_new_customer=created_new_customer,
                conversation_repo=conversation_repo,
            )

        # -- 11. Compute deterministic total & exact-summary confirmation lock -
        if booking_type == "EVENT":
            pkg = booking_repo.get_package(draft_data["package_id"])
            if pkg is None or not pkg.get("is_active", False):
                draft_data.pop("package_id", None)
                draft_data.pop("selected_package_name", None)
                conversation_repo.upsert_draft(
                    conversation_id,
                    {
                        "intent": ai_resp.intent,
                        "booking_type": booking_type,
                        "service_type": service_type,
                        "draft_data": draft_data,
                        "confirmation_status": "NONE",
                        "shown_summary_hash": None,
                        "clarification_failures": 0,
                        "created_booking_id": None,
                    },
                )
                return _persist_and_reply(
                    conversation_id=conversation_id,
                    customer_id=customer_row["id"],
                    customer_message_id=customer_msg_id,
                    reply_text=(
                        "The previously selected package is no longer available. "
                        "Please select from our current packages:\n"
                        f"{_format_packages_list(packages)}"
                    ),
                    intent=ai_resp.intent,
                    conversation_status="active",
                    confirmation_status="NONE",
                    missing_fields=["selected_package"],
                    requires_human=False,
                    handoff_reason=None,
                    created_new_conversation=created_new_conversation,
                    created_new_customer=created_new_customer,
                    conversation_repo=conversation_repo,
                )
            estimated = pricing_service.calculate_event_price(
                int(draft_data["guest_count"]),
                pricing_service.to_decimal(pkg["price_per_person"]),
            )
        else:
            estimated = pricing_service.calculate_food_order_total(
                draft_data["food_items"]
            )

        summary_hash = after_hash

        # Show summary if not yet shown for this exact snapshot.
        if (
            confirmation_status != "AWAITING_CONFIRMATION"
            or shown_summary_hash != summary_hash
        ):
            summary_text = _build_summary(booking_type, draft_data, estimated)
            conversation_repo.upsert_draft(
                conversation_id,
                {
                    "intent": ai_resp.intent,
                    "booking_type": booking_type,
                    "service_type": service_type,
                    "draft_data": draft_data,
                    "confirmation_status": "AWAITING_CONFIRMATION",
                    "shown_summary_hash": summary_hash,
                    "clarification_failures": 0,
                    "created_booking_id": None,
                },
            )
            return _persist_and_reply(
                conversation_id=conversation_id,
                customer_id=customer_row["id"],
                customer_message_id=customer_msg_id,
                reply_text=summary_text,
                intent=ai_resp.intent,
                conversation_status="active",
                confirmation_status="AWAITING_CONFIRMATION",
                missing_fields=["explicit_confirmation"],
                requires_human=False,
                handoff_reason=None,
                created_new_conversation=created_new_conversation,
                created_new_customer=created_new_customer,
                conversation_repo=conversation_repo,
                estimated_price=str(estimated),
            )

        # Exact summary was already shown; evaluate customer's confirmation signal.
        signal = ai_resp.customer_confirmation_signal
        if signal == "REJECTED":
            conversation_repo.upsert_draft(
                conversation_id,
                {
                    "intent": ai_resp.intent,
                    "booking_type": booking_type,
                    "service_type": service_type,
                    "draft_data": draft_data,
                    "confirmation_status": "NONE",
                    "shown_summary_hash": None,
                    "clarification_failures": 0,
                    "created_booking_id": None,
                },
            )
            return _persist_and_reply(
                conversation_id=conversation_id,
                customer_id=customer_row["id"],
                customer_message_id=customer_msg_id,
                reply_text=(
                    "No problem — nothing has been submitted. "
                    "Which details would you like to change?"
                ),
                intent=ai_resp.intent,
                conversation_status="active",
                confirmation_status="NONE",
                missing_fields=["explicit_confirmation"],
                requires_human=False,
                handoff_reason=None,
                created_new_conversation=created_new_conversation,
                created_new_customer=created_new_customer,
                conversation_repo=conversation_repo,
            )

        if signal != "CONFIRMED":
            return _persist_and_reply(
                conversation_id=conversation_id,
                customer_id=customer_row["id"],
                customer_message_id=customer_msg_id,
                reply_text=(
                    "Please reply yes if you'd like me to submit this booking request, "
                    "or let me know what you'd like to change."
                ),
                intent=ai_resp.intent,
                conversation_status="active",
                confirmation_status="AWAITING_CONFIRMATION",
                missing_fields=["explicit_confirmation"],
                requires_human=False,
                handoff_reason=None,
                created_new_conversation=created_new_conversation,
                created_new_customer=created_new_customer,
                conversation_repo=conversation_repo,
                estimated_price=str(estimated),
            )

        # -- 12. Confirmed -> final deterministic BookingService submission -----
        if booking_type == "EVENT":
            booking_req = BookingCreateRequest(
                customer_name=draft_data["customer_name"],
                customer_phone=draft_data["customer_phone"],
                customer_email=draft_data["customer_email"],
                booking_type="EVENT",
                service_type=service_type,
                event_type=draft_data["event_type"],
                event_date=_parse_iso_date(draft_data["event_date"]),
                event_time=_parse_iso_time(draft_data["event_time"]),
                event_location=draft_data["event_location"],
                guest_count=int(draft_data["guest_count"]),
                package_id=draft_data["package_id"],
                special_requests=draft_data.get("special_instructions"),
            )
        else:
            booking_req = BookingCreateRequest(
                customer_name=draft_data["customer_name"],
                customer_phone=draft_data["customer_phone"],
                customer_email=draft_data["customer_email"],
                booking_type="FOOD_ORDER",
                service_type=service_type,
                fulfillment_method=draft_data["fulfillment_method"],
                delivery_address=draft_data.get("delivery_address"),
                special_requests=draft_data.get("special_instructions"),
                booking_items=[
                    BookingItemInput(
                        item_name=item["item_name"],
                        quantity=int(item["quantity"]),
                        unit_price=pricing_service.to_decimal(item["unit_price"]),
                    )
                    for item in draft_data["food_items"]
                ],
            )

        booking_result = booking_service.create_booking(
            booking_req, booking_repo, strict_contract=True
        )

        if isinstance(booking_result, BookingSuccess):
            conversation_repo.upsert_draft(
                conversation_id,
                {
                    "intent": ai_resp.intent,
                    "booking_type": booking_type,
                    "service_type": service_type,
                    "draft_data": draft_data,
                    "confirmation_status": "CONFIRMED",
                    "shown_summary_hash": summary_hash,
                    "clarification_failures": 0,
                    "created_booking_id": booking_result.booking_id,
                },
            )
            reply = (
                f"Thank you! Your request (reference {booking_result.booking_id}) "
                f"has been submitted with status PENDING (estimated price: "
                f"{booking_result.estimated_price}). Mandatory staff approval is "
                "required before the booking is confirmed."
            )
            return _persist_and_reply(
                conversation_id=conversation_id,
                customer_id=customer_row["id"],
                customer_message_id=customer_msg_id,
                reply_text=reply,
                intent=ai_resp.intent,
                conversation_status="active",
                confirmation_status="CONFIRMED",
                missing_fields=[],
                requires_human=False,
                handoff_reason=None,
                created_new_conversation=created_new_conversation,
                created_new_customer=created_new_customer,
                conversation_repo=conversation_repo,
                created_booking_id=booking_result.booking_id,
                booking_status=booking_result.booking_status,
                estimated_price=booking_result.estimated_price,
            )

        if isinstance(booking_result, BookingValidationFailure):
            conversation_repo.upsert_draft(
                conversation_id,
                {
                    "intent": ai_resp.intent,
                    "booking_type": booking_type,
                    "service_type": service_type,
                    "draft_data": draft_data,
                    "confirmation_status": "NONE",
                    "shown_summary_hash": None,
                    "clarification_failures": 0,
                    "created_booking_id": None,
                },
            )
            err_msg = "; ".join(e.message for e in booking_result.errors)
            return _persist_and_reply(
                conversation_id=conversation_id,
                customer_id=customer_row["id"],
                customer_message_id=customer_msg_id,
                reply_text=f"We could not submit the request: {err_msg}",
                intent=ai_resp.intent,
                conversation_status="active",
                confirmation_status="NONE",
                missing_fields=[e.field for e in booking_result.errors],
                requires_human=False,
                handoff_reason=None,
                created_new_conversation=created_new_conversation,
                created_new_customer=created_new_customer,
                conversation_repo=conversation_repo,
            )

        # BookingHandoff
        assert isinstance(booking_result, BookingHandoff)
        draft_payload = {
            "intent": ai_resp.intent,
            "booking_type": booking_type,
            "service_type": service_type,
            "draft_data": draft_data,
            "confirmation_status": "NONE",
            "shown_summary_hash": None,
            "clarification_failures": 0,
            "created_booking_id": booking_result.booking_id,
        }
        return _escalate_to_human(
            conversation_id=conversation_id,
            customer_id=customer_row["id"],
            customer_message_id=customer_msg_id,
            intent=ai_resp.intent,
            handoff_reason="Booking engine returned HUMAN_HANDOFF during final submission.",
            reply_text=booking_result.message,
            draft_payload=draft_payload,
            created_new_conversation=created_new_conversation,
            created_new_customer=created_new_customer,
            conversation_repo=conversation_repo,
        )

    except RepositoryError:
        return ConversationError()
