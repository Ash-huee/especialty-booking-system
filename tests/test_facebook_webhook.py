"""Tests for Phase 4D Facebook Messenger webhook, signature check, and AI flow."""

import hashlib
import hmac
import json

from fastapi.testclient import TestClient
import pytest

from app.api.routes import staff as staff_routes, webhooks
from app.integrations import facebook_client
from app.integrations.facebook_client import (
    FacebookClientError,
    FacebookMessengerClient,
    extract_messaging_events,
    split_messenger_text,
    verify_hub_signature,
)
from app.main import app
from app.models.ai_contract import AIContractResponse
from tests.conversation_fakes import FakeConversationRepository
from tests.fakes import ACTIVE_PACKAGE_ID, FakeBookingRepository, active_package

client = TestClient(app)


def _sign(body: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def _fb_payload(psid: str, text: str, *, is_echo: bool = False) -> bytes:
    payload = {
        "object": "page",
        "entry": [
            {
                "id": "page-1",
                "messaging": [
                    {
                        "sender": {"id": psid},
                        "recipient": {"id": "page-1"},
                        "message": {
                            "mid": "m_123",
                            "text": text,
                            "is_echo": is_echo,
                        },
                    }
                ],
            }
        ],
    }
    return json.dumps(payload).encode("utf-8")


def _ai_resp(**overrides) -> AIContractResponse:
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
    payload = {
        "intent": "GREETING",
        "possible_intents": [],
        "confidence": 0.95,
        "extracted_data": extracted,
        "inferred_or_unverified": {"notes": None, "candidate_fields": []},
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
    def __init__(self, responses) -> None:
        self._responses = list(responses)

    def analyze_message(self, **kwargs) -> AIContractResponse:
        return self._responses.pop(0)


class FakeMessenger:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    def send_text_message(self, recipient_psid: str, text: str) -> None:
        self.sent.append((recipient_psid, text))


def test_verify_hub_signature_and_split_text() -> None:
    """Signature check validates HMAC-SHA256; splitter stays below 2000 chars."""
    raw = b'{"object":"page"}'
    sig = _sign(raw, "my-secret")
    assert verify_hub_signature(raw, sig, "my-secret") is True
    assert verify_hub_signature(raw, "sha256=bad", "my-secret") is False
    assert verify_hub_signature(raw, None, "my-secret") is False
    assert verify_hub_signature(raw, sig, "") is False

    chunks = split_messenger_text("hello " * 500, limit=100)
    assert len(chunks) > 1
    assert all(len(c) <= 100 for c in chunks)


def test_extract_messaging_events_skips_echo_and_handles_attachments() -> None:
    """Echoes are skipped; attachments without text are flagged safely."""
    payload = {
        "object": "page",
        "entry": [
            {
                "messaging": [
                    {"sender": {"id": "u1"}, "message": {"text": "Hi", "is_echo": True}},
                    {"sender": {"id": "u1"}, "delivery": {"mids": ["m1"]}},
                    {"sender": {"id": "u1"}, "message": {"attachments": [{"type": "image"}]}},
                    {"sender": {"id": "u2"}, "postback": {"title": "Book Event", "payload": "BOOK"}},
                ]
            }
        ],
    }
    events = extract_messaging_events(payload)
    assert len(events) == 2
    assert events[0]["sender_psid"] == "u1" and events[0]["has_unsupported_attachment"] is True
    assert events[1]["sender_psid"] == "u2" and events[1]["text"] == "Book Event"


def test_messenger_send_client_masks_token_on_error(monkeypatch) -> None:
    """Send API uses Bearer header and never leaks Page token in exceptions."""
    captured = {}

    class FakeResp:
        status_code = 400

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["url"] = url
        captured["headers"] = headers
        captured["json"] = json
        return FakeResp()

    monkeypatch.setattr(facebook_client.httpx, "post", fake_post)
    fb = FacebookMessengerClient(page_access_token="super-secret-fb-token", graph_version="v22.0")
    with pytest.raises(FacebookClientError) as exc_info:
        fb.send_text_message("psid-1", "Hello!")
    assert captured["headers"]["Authorization"] == "Bearer super-secret-fb-token"
    assert "super-secret-fb-token" not in str(exc_info.value)


def test_get_facebook_webhook_verification(monkeypatch) -> None:
    """GET /webhooks/facebook validates hub.verify_token and returns challenge."""
    monkeypatch.setattr(webhooks.settings, "FACEBOOK_VERIFY_TOKEN", "")
    assert client.get("/webhooks/facebook").status_code == 503

    monkeypatch.setattr(webhooks.settings, "FACEBOOK_VERIFY_TOKEN", "verify-123")
    bad = client.get(
        "/webhooks/facebook",
        params={"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "999"},
    )
    assert bad.status_code == 403

    ok = client.get(
        "/webhooks/facebook",
        params={"hub.mode": "subscribe", "hub.verify_token": "verify-123", "hub.challenge": "ch_abc"},
    )
    assert ok.status_code == 200
    assert ok.text == "ch_abc"


def test_post_facebook_webhook_signature_and_end_to_end_booking(monkeypatch) -> None:
    """Signed Messenger turns collect PSID + contact + event details and create PENDING booking."""
    conv_repo = FakeConversationRepository()
    book_repo = FakeBookingRepository(
        packages={ACTIVE_PACKAGE_ID: active_package("500.00")}
    )
    messenger = FakeMessenger()
    gemini = StubGemini(
        [
            _ai_resp(intent="GREETING"),
            _ai_resp(
                intent="BOOK_EVENT",
                extracted_data={
                    "booking_type": "EVENT",
                    "event_type": "birthday",
                    "event_date": "2026-12-29",
                    "event_time": "18:00",
                    "event_location": "Garden Hall",
                    "guest_count": 20,
                    "customer_name": "Mia Cruz",
                    "customer_phone": "+639171112222",
                    "customer_email": "mia@example.com",
                    "selected_package_name": "Fiesta Package",
                },
            ),
            _ai_resp(intent="BOOK_EVENT", customer_confirmation_signal="CONFIRMED"),
        ]
    )

    monkeypatch.setattr(webhooks.settings, "FACEBOOK_APP_SECRET", "app-secret-xyz")
    monkeypatch.setattr(webhooks, "get_conversation_repository", lambda: conv_repo)
    monkeypatch.setattr(webhooks, "get_booking_repository", lambda: book_repo)
    monkeypatch.setattr(webhooks, "get_gemini", lambda: gemini)
    monkeypatch.setattr(webhooks, "get_messenger_client", lambda: messenger)

    # Bad signature rejected
    raw1 = _fb_payload("psid-99", "Hi!")
    assert (
        client.post(
            "/webhooks/facebook",
            content=raw1,
            headers={"X-Hub-Signature-256": "sha256=invalid"},
        ).status_code
        == 403
    )

    # Echo ignored (0 processed)
    echo_raw = _fb_payload("psid-99", "Hi!", is_echo=True)
    r_echo = client.post(
        "/webhooks/facebook",
        content=echo_raw,
        headers={"X-Hub-Signature-256": _sign(echo_raw, "app-secret-xyz")},
    )
    assert r_echo.status_code == 200
    assert r_echo.json()["processed"] == 0

    # Turn 1: Greeting from PSID-only customer
    r1 = client.post(
        "/webhooks/facebook",
        content=raw1,
        headers={"X-Hub-Signature-256": _sign(raw1, "app-secret-xyz")},
    )
    assert r1.status_code == 200
    assert r1.json() == {"status": "ok", "processed": 1, "replies_sent": 1}
    assert conv_repo.customers[0]["facebook_id"] == "psid-99"
    assert conv_repo.conversations[0]["channel"] == "facebook"

    # Turn 2: Full event details -> summary shown
    raw2 = _fb_payload("psid-99", "Book birthday ...")
    r2 = client.post(
        "/webhooks/facebook",
        content=raw2,
        headers={"X-Hub-Signature-256": _sign(raw2, "app-secret-xyz")},
    )
    assert r2.status_code == 200
    assert "10000.00" in messenger.sent[-1][1]
    assert conv_repo.customers[0]["email"] == "mia@example.com"

    # Turn 3: Confirmed -> PENDING booking created
    raw3 = _fb_payload("psid-99", "Yes submit")
    r3 = client.post(
        "/webhooks/facebook",
        content=raw3,
        headers={"X-Hub-Signature-256": _sign(raw3, "app-secret-xyz")},
    )
    assert r3.status_code == 200
    assert len(book_repo.created_bookings) == 1
    assert book_repo.created_bookings[0]["status"] == "PENDING"
    assert "PENDING" in messenger.sent[-1][1]


def test_staff_reply_to_facebook_conversation_delivers_to_messenger(monkeypatch) -> None:
    """Staff replying on a facebook conversation delivers outbound Messenger text."""
    conv_repo = FakeConversationRepository()
    cust = conv_repo.create_facebook_customer("psid-777", name="Leo")
    conv = conv_repo.create_conversation(cust["id"], "facebook")
    messenger = FakeMessenger()

    monkeypatch.setattr(staff_routes.settings, "STAFF_API_KEY", "staff-key")
    monkeypatch.setattr(staff_routes, "get_conversation_repository", lambda: conv_repo)
    monkeypatch.setattr(staff_routes, "get_messenger_client", lambda: messenger)

    res = client.post(
        f"/staff/conversations/{conv['id']}/reply",
        headers={"X-Staff-Key": "staff-key"},
        json={"reviewed_by": "Staff A", "message": "Your quote is ready!"},
    )
    assert res.status_code == 200
    assert messenger.sent == [("psid-777", "Your quote is ready!")]
