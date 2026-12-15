"""Unit tests for the Phase 4B AI conversation orchestrator.

Uses fake Gemini NLU outputs + fake repositories so all business rules,
slot retention, confirmation locking, and handoffs are verified cleanly
without external API calls or credentials.
"""

from app.integrations.gemini_client import GeminiClientError
from app.models.ai_contract import AIContractResponse
from app.models.conversation import AIConversationMessageResult
from app.services import ai_conversation_service
from tests.conversation_fakes import FakeConversationRepository
from tests.fakes import ACTIVE_PACKAGE_ID, FakeBookingRepository, active_package


def _ai_response(**overrides) -> AIContractResponse:
    extracted = {
        "customer_name": None,
        "customer_phone": None,
        "customer_email": None,
        "booking_type": None,
        "service_type": None,
        "event_type": None,
        "event_date": None,
        "event_time": None,
        "event_location": None,
        "guest_count": None,
        "selected_package_name": None,
        "food_items": [],
        "fulfillment_method": None,
        "delivery_address": None,
        "special_instructions": None,
        "target_booking_reference": None,
    }
    extracted.update(overrides.pop("extracted_data", {}))
    inferred = {"notes": None, "candidate_fields": []}
    inferred.update(overrides.pop("inferred_or_unverified", {}))
    payload = {
        "intent": "GREETING",
        "possible_intents": [],
        "confidence": 0.9,
        "extracted_data": extracted,
        "inferred_or_unverified": inferred,
        "missing_fields": [],
        "requires_clarification": False,
        "clarification_question": None,
        "customer_confirmation_signal": "NONE",
        "requires_human": False,
        "handoff_reason": None,
    }
    payload.update(overrides)
    return AIContractResponse.model_validate(payload)


class StubGemini:
    """Returns a scripted sequence of AIContractResponse objects (or raises)."""

    def __init__(self, responses) -> None:
        self._responses = list(responses)
        self.calls = []

    def analyze_message(self, **kwargs):
        self.calls.append(kwargs)
        next_item = self._responses.pop(0)
        if isinstance(next_item, Exception):
            raise next_item
        return next_item


def _sample_booking_repo(**kwargs) -> FakeBookingRepository:
    menu_items = {
        "menu-1": {
            "id": "menu-1",
            "name": "Chicken Tray",
            "description": "Tray",
            "category": "food_tray",
            "unit_price": "650.00",
            "is_active": True,
        },
        "menu-2": {
            "id": "menu-2",
            "name": "Pasta Tray",
            "description": "Tray",
            "category": "food_tray",
            "unit_price": "550.00",
            "is_active": True,
        },
    }
    return FakeBookingRepository(
        packages={ACTIVE_PACKAGE_ID: active_package("500.00")},
        menu_items=menu_items,
        **kwargs,
    )


def _send(conv_repo, book_repo, gemini, message: str, email: str = ""):
    return ai_conversation_service.handle_ai_message(
        customer_name="Ana Lopez",
        customer_phone="+10000000001",
        customer_email=email,
        channel="local_test",
        message_text=message,
        conversation_repo=conv_repo,
        booking_repo=book_repo,
        gemini_client=gemini,
    )


def test_ambiguous_request_asks_clarification_and_escalates_after_three_failures() -> None:
    """Ambiguous messages do not guess booking_type; 3 unclear turns escalate."""
    conv_repo = FakeConversationRepository()
    book_repo = _sample_booking_repo()
    unknown = _ai_response(
        intent="UNKNOWN",
        possible_intents=["BOOK_EVENT", "ORDER_FOOD"],
        confidence=0.4,
        inferred_or_unverified={
            "notes": "Could be event or food order.",
            "candidate_fields": [
                {
                    "field": "guest_count",
                    "raw_phrase": "30 people",
                    "reason_unverified": "Unclear if event guests or meal count.",
                }
            ],
        },
        missing_fields=["booking_type"],
        requires_clarification=True,
        clarification_question="Are you planning an event with catering, or would you like to order food?",
    )
    gemini = StubGemini([unknown, unknown, unknown])

    r1 = _send(conv_repo, book_repo, gemini, "Chicken meals for 30 people")
    assert isinstance(r1, AIConversationMessageResult)
    assert r1.intent == "UNKNOWN"
    assert r1.requires_human is False
    assert conv_repo.drafts[r1.conversation_id]["booking_type"] is None
    assert book_repo.created_bookings == []

    r2 = _send(conv_repo, book_repo, gemini, "Something nice next month")
    assert r2.requires_human is False

    r3 = _send(conv_repo, book_repo, gemini, "Idk just arrange something")
    assert r3.requires_human is True
    assert r3.conversation_status == "human_handoff"


def test_ask_packages_uses_db_catalog_and_never_invents_prices() -> None:
    """ASK_PACKAGES returns real DB packages; empty catalog escalates safely."""
    conv_repo = FakeConversationRepository()
    book_repo = _sample_booking_repo()
    gemini = StubGemini([_ai_response(intent="ASK_PACKAGES")])

    res = _send(conv_repo, book_repo, gemini, "How much are your packages?")
    assert "Fiesta Package" in res.reply
    assert "500.00" in res.reply

    empty_book_repo = FakeBookingRepository(packages={})
    res_empty = _send(
        FakeConversationRepository(),
        empty_book_repo,
        StubGemini([_ai_response(intent="ASK_PACKAGES")]),
        "How much are your packages?",
    )
    assert res_empty.requires_human is True


def test_multi_turn_event_booking_omits_email_initially_then_locks_confirmation() -> None:
    """Full EVENT flow: one question at a time, DB package, summary lock, PENDING creation."""
    conv_repo = FakeConversationRepository()
    book_repo = _sample_booking_repo()
    gemini = StubGemini(
        [
            # Turn 1: wants catering, no event_type yet
            _ai_response(intent="BOOK_EVENT"),
            # Turn 2: provides event details without email or package
            _ai_response(
                intent="BOOK_EVENT",
                extracted_data={
                    "booking_type": "EVENT",
                    "event_type": "wedding",
                    "event_date": "2026-12-20",
                    "event_time": "18:00",
                    "event_location": "Grand Oak Hall",
                    "guest_count": 40,
                },
            ),
            # Turn 3: provides email -> now backend presents DB packages
            _ai_response(
                intent="BOOK_EVENT",
                extracted_data={"customer_email": "ana@example.com"},
            ),
            # Turn 4: selects DB package -> backend shows complete summary & locks hash
            _ai_response(
                intent="BOOK_EVENT",
                extracted_data={"selected_package_name": "Fiesta Package"},
            ),
            # Turn 5: ambiguous reply -> does NOT create booking
            _ai_response(
                intent="BOOK_EVENT",
                customer_confirmation_signal="AMBIGUOUS",
            ),
            # Turn 6: explicit confirmation -> creates PENDING booking (20000.00)
            _ai_response(
                intent="BOOK_EVENT",
                customer_confirmation_signal="CONFIRMED",
            ),
        ]
    )

    r1 = _send(conv_repo, book_repo, gemini, "I want to book catering", email="")
    assert r1.missing_fields[0] == "event_type"

    r2 = _send(
        conv_repo,
        book_repo,
        gemini,
        "Wedding on 2026-12-20 at 18:00 at Grand Oak Hall for 40 guests",
    )
    assert r2.missing_fields == ["customer_email", "selected_package"]
    assert "email" in r2.reply.lower()

    r3 = _send(conv_repo, book_repo, gemini, "My email is ana@example.com")
    assert r3.missing_fields == ["selected_package"]
    assert "Fiesta Package" in r3.reply
    assert "500.00" in r3.reply

    r4 = _send(conv_repo, book_repo, gemini, "I'll take Fiesta Package")
    assert r4.confirmation_status == "AWAITING_CONFIRMATION"
    assert "20000.00" in r4.reply
    assert book_repo.created_bookings == []

    r5 = _send(conv_repo, book_repo, gemini, "Hmm maybe")
    assert r5.created_booking_id is None
    assert book_repo.created_bookings == []

    r6 = _send(conv_repo, book_repo, gemini, "Yes, please submit it")
    assert r6.created_booking_id is not None
    assert r6.booking_status == "PENDING"
    assert r6.estimated_price == "20000.00"
    assert len(book_repo.created_bookings) == 1
    assert book_repo.created_bookings[0]["status"] == "PENDING"
    assert book_repo.created_bookings[0]["event_type"] == "wedding"

    # Turn 7: follow-up message never creates a duplicate booking.
    r7 = _send(conv_repo, book_repo, gemini, "Yes submit again")
    assert len(book_repo.created_bookings) == 1
    assert r7.created_booking_id == r6.created_booking_id


def test_material_change_invalidates_confirmation() -> None:
    """Changing guest_count after summary invalidates prior confirmation."""
    conv_repo = FakeConversationRepository()
    book_repo = _sample_booking_repo()
    gemini = StubGemini(
        [
            _ai_response(
                intent="BOOK_EVENT",
                extracted_data={
                    "booking_type": "EVENT",
                    "event_type": "birthday",
                    "event_date": "2026-12-22",
                    "event_time": "17:00",
                    "event_location": "Clubhouse",
                    "guest_count": 20,
                    "customer_email": "ana@example.com",
                    "selected_package_name": "Fiesta Package",
                },
            ),
            # Customer changes guest_count AND says confirmed in same breath -> invalidated!
            _ai_response(
                intent="BOOK_EVENT",
                extracted_data={"guest_count": 30},
                customer_confirmation_signal="CONFIRMED",
            ),
            _ai_response(
                intent="BOOK_EVENT",
                customer_confirmation_signal="CONFIRMED",
            ),
        ]
    )

    r1 = _send(conv_repo, book_repo, gemini, "Book birthday ...", email="ana@example.com")
    assert r1.confirmation_status == "AWAITING_CONFIRMATION"
    assert "10000.00" in r1.reply

    r2 = _send(conv_repo, book_repo, gemini, "Actually make it 30 guests, yes submit")
    assert r2.created_booking_id is None
    assert r2.confirmation_status == "AWAITING_CONFIRMATION"
    assert "15000.00" in r2.reply
    assert book_repo.created_bookings == []

    r3 = _send(conv_repo, book_repo, gemini, "Yes, 30 guests is correct")
    assert r3.booking_status == "PENDING"
    assert r3.estimated_price == "15000.00"


def test_event_full_capacity_rejects_date() -> None:
    """Collecting a full event date informs the customer and does not store it."""
    conv_repo = FakeConversationRepository()
    book_repo = _sample_booking_repo(max_events=2, active_count=2)
    gemini = StubGemini(
        [
            _ai_response(
                intent="BOOK_EVENT",
                extracted_data={
                    "booking_type": "EVENT",
                    "event_type": "birthday",
                    "event_date": "2026-12-25",
                },
            )
        ]
    )

    res = _send(conv_repo, book_repo, gemini, "Birthday on 2026-12-25")
    assert "maximum of 2 events per day" in res.reply
    assert conv_repo.drafts[res.conversation_id]["draft_data"].get("event_date") is None


def test_food_order_pickup_and_delivery_handoff() -> None:
    """PICKUP computes DB menu total & creates PENDING; DELIVERY hands off for fee."""
    # PICKUP flow
    conv_pickup = FakeConversationRepository()
    book_pickup = _sample_booking_repo()
    gemini_pickup = StubGemini(
        [
            _ai_response(
                intent="ORDER_FOOD",
                extracted_data={
                    "booking_type": "FOOD_ORDER",
                    "food_items": [{"item_name": "Chicken Tray", "quantity": 2}],
                    "customer_email": "ana@example.com",
                },
            ),
            _ai_response(
                intent="ORDER_FOOD",
                extracted_data={"fulfillment_method": "PICKUP"},
            ),
            _ai_response(
                intent="ORDER_FOOD",
                customer_confirmation_signal="CONFIRMED",
            ),
        ]
    )

    p1 = _send(conv_pickup, book_pickup, gemini_pickup, "2 Chicken Trays", email="ana@example.com")
    assert p1.missing_fields == ["fulfillment_method"]
    assert "pick up" in p1.reply.lower()

    p2 = _send(conv_pickup, book_pickup, gemini_pickup, "Pickup please")
    assert p2.confirmation_status == "AWAITING_CONFIRMATION"
    assert "1300.00" in p2.reply

    p3 = _send(conv_pickup, book_pickup, gemini_pickup, "Yes submit")
    assert p3.booking_status == "PENDING"
    assert p3.estimated_price == "1300.00"
    assert book_pickup.created_bookings[0]["fulfillment_method"] == "PICKUP"

    # DELIVERY flow -> escalates to human_handoff for delivery fee confirmation
    conv_delivery = FakeConversationRepository()
    book_delivery = _sample_booking_repo()
    gemini_delivery = StubGemini(
        [
            _ai_response(
                intent="ORDER_FOOD",
                extracted_data={
                    "booking_type": "FOOD_ORDER",
                    "food_items": [{"item_name": "Pasta Tray", "quantity": 3}],
                    "fulfillment_method": "DELIVERY",
                    "delivery_address": "45 Maple Street",
                    "customer_email": "ana@example.com",
                },
            )
        ]
    )
    d1 = _send(
        conv_delivery,
        book_delivery,
        gemini_delivery,
        "Deliver 3 Pasta Trays to 45 Maple Street",
        email="ana@example.com",
    )
    assert d1.requires_human is True
    assert d1.conversation_status == "human_handoff"
    assert "delivery fee" in (d1.handoff_reason or "").lower()
    assert book_delivery.created_bookings == []


def test_modify_request_and_gemini_error_escalate_safely() -> None:
    """MODIFY_REQUEST and GeminiClientError both transition to human_handoff."""
    conv1 = FakeConversationRepository()
    res1 = _send(
        conv1,
        _sample_booking_repo(),
        StubGemini([_ai_response(intent="MODIFY_REQUEST")]),
        "Change my booking date please",
    )
    assert res1.requires_human is True
    assert res1.conversation_status == "human_handoff"

    conv2 = FakeConversationRepository()
    res2 = _send(
        conv2,
        _sample_booking_repo(),
        StubGemini([GeminiClientError("Gemini down")]),
        "Hello",
    )
    assert res2.requires_human is True
    assert res2.conversation_status == "human_handoff"
