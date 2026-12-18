"""Tests for Phase 5 local Web Chat & Staff Dashboard UI routes."""

from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app

client = TestClient(app)


def test_root_redirects_to_chat() -> None:
    """GET / redirects to /chat."""
    resp = client.get("/", follow_redirects=False)
    assert resp.status_code == 307
    assert resp.headers["location"] == "/chat"


def test_chat_ui_renders_and_leaks_no_secrets() -> None:
    """GET /chat returns HTML calling /conversations/ai-messages without secrets."""
    resp = client.get("/chat")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "/conversations/ai-messages" in resp.text
    for secret in (
        settings.SUPABASE_SERVICE_ROLE_KEY,
        settings.GEMINI_API_KEY,
        settings.STAFF_API_KEY,
    ):
        if secret:
            assert secret not in resp.text


def test_staff_ui_renders_and_leaks_no_secrets() -> None:
    """GET /staff-ui returns HTML calling /staff/* without embedded secrets."""
    resp = client.get("/staff-ui")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "/staff/reports/summary" in resp.text
    assert "/staff/exports/bookings.xlsx" in resp.text
    assert "/payment-status" in resp.text
    assert "Mark Paid" in resp.text
    assert "Mark Unpaid" in resp.text
    assert "Paid Revenue" in resp.text
    for secret in (
        settings.SUPABASE_SERVICE_ROLE_KEY,
        settings.GEMINI_API_KEY,
        settings.STAFF_API_KEY,
    ):
        if secret:
            assert secret not in resp.text
