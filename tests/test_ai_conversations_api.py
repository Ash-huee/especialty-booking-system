"""API tests for Phase 4B POST /conversations/ai-messages."""

from fastapi.testclient import TestClient

from app.api.routes import conversations
from app.main import app
from app.models.ai_contract import AIContractResponse
from tests.conversation_fakes import FakeConversationRepository
from tests.fakes import ACTIVE_PACKAGE_ID, FakeBookingRepository, active_package

client = TestClient(app)


def _payload(**overrides) -> dict:
    base = {
        "customer_name": "Ana Lopez",
        "customer_phone": "+10000000001",
        "channel": "local_test",
        "message": "Hello!",
    }
    base.update(overrides)
    return base


class FakeGemini:
    def __init__(self, response: AIContractResponse) -> None:
        self._response = response

    def analyze_message(self, **kwargs) -> AIContractResponse:
        return self._response


def _greeting() -> AIContractResponse:
    return AIContractResponse.model_validate(
        {
            "intent": "GREETING",
            "possible_intents": [],
            "confidence": 0.96,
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


def test_ai_message_greeting_returns_200_and_stores_assistant_reply(monkeypatch) -> None:
    """Valid AI conversation turn returns 200 and appends customer + assistant messages."""
    conv_repo = FakeConversationRepository()
    book_repo = FakeBookingRepository(packages={ACTIVE_PACKAGE_ID: active_package("500.00")})
    monkeypatch.setattr(conversations, "get_repository", lambda: conv_repo)
    monkeypatch.setattr(conversations, "get_booking_repository", lambda: book_repo)
    monkeypatch.setattr(conversations, "get_gemini", lambda: FakeGemini(_greeting()))

    response = client.post("/conversations/ai-messages", json=_payload())

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "success"
    assert body["intent"] == "GREETING"
    assert body["assistant_message_id"]
    assert len(conv_repo.messages) == 2
    assert [m["sender"] for m in conv_repo.messages] == ["customer", "assistant"]


def test_ai_message_human_handoff_returns_202(monkeypatch) -> None:
    """Human handoff maps to HTTP 202 and human_handoff conversation status."""
    conv_repo = FakeConversationRepository()
    book_repo = FakeBookingRepository()
    handoff = AIContractResponse.model_validate(
        {
            **_greeting().model_dump(),
            "intent": "HUMAN_HANDOFF",
            "requires_human": True,
            "handoff_reason": "Customer requested staff.",
        }
    )
    monkeypatch.setattr(conversations, "get_repository", lambda: conv_repo)
    monkeypatch.setattr(conversations, "get_booking_repository", lambda: book_repo)
    monkeypatch.setattr(conversations, "get_gemini", lambda: FakeGemini(handoff))

    response = client.post(
        "/conversations/ai-messages",
        json=_payload(message="Please connect me to a human"),
    )

    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "human_handoff"
    assert body["conversation_status"] == "human_handoff"
    assert body["requires_human"] is True


def test_ai_message_unconfigured_gemini_returns_503(monkeypatch) -> None:
    """Missing GEMINI_API_KEY returns 503 without leaking secrets."""
    monkeypatch.setattr(conversations, "get_repository", lambda: FakeConversationRepository())
    monkeypatch.setattr(conversations, "get_booking_repository", lambda: FakeBookingRepository())
    monkeypatch.setattr(conversations, "get_gemini", lambda: None)

    response = client.post("/conversations/ai-messages", json=_payload())
    assert response.status_code == 503
    assert response.json()["status"] == "error"


def test_ai_message_rejects_facebook_channel_with_422(monkeypatch) -> None:
    """Unsupported channel returns 422 before calling Gemini or writing to DB."""
    conv_repo = FakeConversationRepository()
    monkeypatch.setattr(conversations, "get_repository", lambda: conv_repo)
    monkeypatch.setattr(conversations, "get_booking_repository", lambda: FakeBookingRepository())
    monkeypatch.setattr(conversations, "get_gemini", lambda: FakeGemini(_greeting()))

    response = client.post(
        "/conversations/ai-messages",
        json=_payload(channel="facebook"),
    )
    assert response.status_code == 422
    assert response.json()["errors"][0]["code"] == "UNSUPPORTED_CHANNEL"
    assert conv_repo.messages == []
