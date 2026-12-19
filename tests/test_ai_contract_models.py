"""Unit tests for Phase 4B AI contract models, strict booking rules, and Gemini client."""

import json
from pathlib import Path
import re

from pydantic import ValidationError as PydanticValidationError
import pytest

from app.integrations import gemini_client
from app.integrations.gemini_client import GeminiClient, GeminiClientError
from app.models.ai_contract import AIContractResponse, get_gemini_response_json_schema
from app.services import booking_service
from app.services.booking_service import BookingSuccess, BookingValidationFailure
from tests.fakes import ACTIVE_PACKAGE_ID, FakeBookingRepository, active_package, make_food_order_request, make_request


def test_all_documented_contract_examples_validate() -> None:
    """Every JSON example in docs/ai-contract-v1.md parses under AIContractResponse."""
    doc = Path("docs/ai-contract-v1.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```json\n(.*?)\n```", doc, flags=re.S)
    assert len(blocks) == 13  # 1 JSON schema + 12 examples
    for raw in blocks[1:]:
        parsed = AIContractResponse.model_validate_json(raw)
        assert 0.0 <= parsed.confidence <= 1.0


def test_schema_rejects_extra_fields_and_price_injection() -> None:
    """AI response cannot smuggle extra keys or unit_price/estimated_price."""
    payload = {
        "intent": "ORDER_FOOD",
        "possible_intents": [],
        "confidence": 0.99,
        "extracted_data": {
            "customer_name": "Ana",
            "customer_phone": "+10000000001",
            "customer_email": "ana@example.com",
            "booking_type": "FOOD_ORDER",
            "service_type": "food_trays",
            "event_type": None,
            "event_date": None,
            "event_time": None,
            "event_location": None,
            "guest_count": None,
            "selected_package_name": None,
            "food_items": [{"item_name": "Chicken Tray", "quantity": 2}],
            "fulfillment_method": "PICKUP",
            "delivery_address": None,
            "special_instructions": None,
            "target_booking_reference": None,
            "estimated_price": "1.00",
        },
        "inferred_or_unverified": {"notes": None, "candidate_fields": []},
        "missing_fields": [],
        "requires_clarification": False,
        "clarification_question": None,
        "customer_confirmation_signal": "NONE",
        "requires_human": False,
        "handoff_reason": None,
    }
    with pytest.raises(PydanticValidationError):
        AIContractResponse.model_validate(payload)


def test_schema_enforces_handoff_and_unknown_consistency() -> None:
    """requires_human requires handoff_reason; UNKNOWN requires clarification or human."""
    base = {
        "intent": "UNKNOWN",
        "possible_intents": ["BOOK_EVENT", "ORDER_FOOD"],
        "confidence": 0.4,
        "extracted_data": {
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
        },
        "inferred_or_unverified": {"notes": None, "candidate_fields": []},
        "missing_fields": ["booking_type"],
        "requires_clarification": False,
        "clarification_question": None,
        "customer_confirmation_signal": "NONE",
        "requires_human": False,
        "handoff_reason": None,
    }
    with pytest.raises(PydanticValidationError):
        AIContractResponse.model_validate(base)

    base["requires_human"] = True
    with pytest.raises(PydanticValidationError):
        AIContractResponse.model_validate(base)


def test_gemini_json_schema_has_expected_properties() -> None:
    """Gemini schema includes required fields and forbids additionalProperties."""
    schema = get_gemini_response_json_schema()
    assert schema["additionalProperties"] is False
    assert "extracted_data" in schema["properties"]
    assert "estimated_price" not in schema["properties"]["extracted_data"]["properties"]


def test_strict_contract_requires_email_event_type_package_and_fulfillment() -> None:
    """Phase 4B strict booking submission enforces mandatory email, package, and fulfillment."""
    repo = FakeBookingRepository(
        packages={ACTIVE_PACKAGE_ID: active_package("500.00")}
    )

    missing_event = booking_service.create_booking(
        make_request(customer_email="", package_id=None),
        repo,
        strict_contract=True,
    )
    assert isinstance(missing_event, BookingValidationFailure)
    codes = {e.code for e in missing_event.errors}
    assert {"REQUIRED_CUSTOMER_EMAIL", "REQUIRED_EVENT_TYPE", "REQUIRED_PACKAGE_ID"} <= codes

    valid_event = booking_service.create_booking(
        make_request(
            customer_email="ana@example.com",
            event_type="wedding",
            package_id=ACTIVE_PACKAGE_ID,
            guest_count=10,
        ),
        repo,
        strict_contract=True,
    )
    assert isinstance(valid_event, BookingSuccess)
    assert valid_event.booking_status == "PENDING"
    assert valid_event.estimated_price == "5000.00"
    assert repo.created_bookings[-1]["event_type"] == "wedding"

    missing_delivery_addr = booking_service.create_booking(
        make_food_order_request(
            customer_email="ana@example.com",
            fulfillment_method="DELIVERY",
            delivery_address=None,
        ),
        repo,
        strict_contract=True,
    )
    assert isinstance(missing_delivery_addr, BookingValidationFailure)
    assert missing_delivery_addr.errors[0].code == "REQUIRED_DELIVERY_ADDRESS"


def test_gemini_client_unconfigured_returns_none(monkeypatch) -> None:
    """Missing GEMINI_API_KEY returns None cleanly without crashing."""
    monkeypatch.setattr(gemini_client.settings, "GEMINI_API_KEY", "")
    assert gemini_client.get_gemini_client() is None


def test_gemini_client_parses_mocked_interaction_and_rejects_bad_json(monkeypatch) -> None:
    """GeminiClient invokes client.interactions.create and validates JSON strictly."""
    valid_json = json.dumps(
        {
            "intent": "GREETING",
            "possible_intents": [],
            "confidence": 0.95,
            "extracted_data": {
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
            },
            "inferred_or_unverified": {"notes": None, "candidate_fields": []},
            "missing_fields": [],
            "requires_clarification": False,
            "clarification_question": None,
            "customer_confirmation_signal": "NONE",
            "requires_human": False,
            "handoff_reason": None,
        }
    )

    class FakeInteraction:
        def __init__(self, output_text: str) -> None:
            self.output_text = output_text

    class FakeInteractions:
        def __init__(self, text: str) -> None:
            self._text = text
            self.calls = []

        def create(self, **kwargs):
            self.calls.append(kwargs)
            return FakeInteraction(self._text)

    class FakeGenAI:
        def __init__(self, api_key: str) -> None:
            self.api_key = api_key
            self.interactions = FakeInteractions(valid_json)

    monkeypatch.setattr(gemini_client.genai, "Client", FakeGenAI)
    client = GeminiClient(api_key="fake-secret-key", model="gemini-4-hydrogen")
    parsed = client.analyze_message(
        latest_message="Hi",
        history=[],
        draft_state={},
        customer={"name": "Ana", "phone": "+1", "email": None},
        packages=[],
        menu_items=[],
    )
    assert parsed.intent == "GREETING"
    call_kwargs = client._client.interactions.calls[0]
    assert call_kwargs["response_format"]["type"] == "text"
    assert call_kwargs["response_format"]["mime_type"] == "application/json"
    assert call_kwargs["generation_config"]["thinking_level"] == "low"

    client._client.interactions = FakeInteractions('{"intent": "GREETING", "unexpected": 1}')
    with pytest.raises(GeminiClientError) as exc_info:
        client.analyze_message(
            latest_message="Hi",
            history=[],
            draft_state={},
            customer={"name": "Ana", "phone": "+1", "email": None},
            packages=[],
            menu_items=[],
        )
    assert "fake-secret-key" not in str(exc_info.value)


def test_gemini_client_sets_bounded_http_options(monkeypatch) -> None:
    """GeminiClient configures bounded timeout and retry_options to avoid UI hangs."""
    captured = {}

    class SpyGenAI:
        def __init__(self, api_key: str, http_options: dict | None = None) -> None:
            captured["api_key"] = api_key
            captured["http_options"] = http_options

    monkeypatch.setattr(gemini_client.genai, "Client", SpyGenAI)
    GeminiClient(api_key="fake-secret-key", model="gemini-4-hydrogen")
    assert captured["http_options"]["timeout"] == 15000
    assert captured["http_options"]["retry_options"]["attempts"] == 1
