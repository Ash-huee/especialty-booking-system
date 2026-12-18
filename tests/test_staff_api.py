"""API tests for Phase 4C /staff/* endpoints and authentication."""

from fastapi.testclient import TestClient

from app.api.routes import staff as staff_routes
from app.main import app
from app.services import booking_service, conversation_manager
from tests.conversation_fakes import FakeConversationRepository
from tests.fakes import ACTIVE_PACKAGE_ID, FakeBookingRepository, active_package, make_request

client = TestClient(app)


def test_staff_auth_requires_configured_and_matching_key(monkeypatch) -> None:
    """Missing STAFF_API_KEY -> 503; wrong/missing header -> 401."""
    monkeypatch.setattr(staff_routes.settings, "STAFF_API_KEY", "")
    r_unconf = client.get("/staff/bookings")
    assert r_unconf.status_code == 503

    monkeypatch.setattr(staff_routes.settings, "STAFF_API_KEY", "secret-staff-key")
    monkeypatch.setattr(staff_routes, "get_booking_repository", lambda: FakeBookingRepository())
    assert client.get("/staff/bookings").status_code == 401
    assert client.get("/staff/bookings", headers={"X-Staff-Key": "wrong"}).status_code == 401
    assert client.get("/staff/bookings", headers={"X-Staff-Key": "secret-staff-key"}).status_code == 200


def test_staff_approve_cancel_and_detail_endpoints(monkeypatch) -> None:
    """GET /staff/bookings/{id}, POST approve, and POST cancel work end-to-end."""
    book_repo = FakeBookingRepository(
        packages={ACTIVE_PACKAGE_ID: active_package("500.00")}
    )
    created = booking_service.create_booking(
        make_request(
            customer_email="ana@example.com",
            event_type="wedding",
            package_id=ACTIVE_PACKAGE_ID,
            guest_count=10,
        ),
        book_repo,
        strict_contract=True,
    )
    bid = created.booking_id

    monkeypatch.setattr(staff_routes.settings, "STAFF_API_KEY", "secret-staff-key")
    monkeypatch.setattr(staff_routes, "get_booking_repository", lambda: book_repo)
    headers = {"X-Staff-Key": "secret-staff-key"}

    detail = client.get(f"/staff/bookings/{bid}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["booking"]["status"] == "PENDING"
    assert detail.json()["customer"]["email"] == "ana@example.com"

    approved = client.post(
        f"/staff/bookings/{bid}/approve",
        headers=headers,
        json={"reviewed_by": "Manager Ana", "staff_notes": "Approved"},
    )
    assert approved.status_code == 200
    assert approved.json()["booking"]["status"] == "CONFIRMED"

    cancelled = client.post(
        f"/staff/bookings/{bid}/cancel",
        headers=headers,
        json={"reviewed_by": "Manager Ana", "staff_notes": "Customer requested cancel"},
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["booking"]["status"] == "CANCELLED"


def test_staff_conversations_list_and_reply_endpoints(monkeypatch) -> None:
    """GET /staff/conversations and POST reply manage handoff queues."""
    conv_repo = FakeConversationRepository()
    msg_res = conversation_manager.handle_customer_message(
        "Ana", "+10000000001", "", "local_test", "Need staff", conv_repo
    )
    cid = msg_res.conversation_id
    conv_repo.update_conversation_status(cid, "human_handoff")

    monkeypatch.setattr(staff_routes.settings, "STAFF_API_KEY", "secret-staff-key")
    monkeypatch.setattr(staff_routes, "get_conversation_repository", lambda: conv_repo)
    headers = {"X-Staff-Key": "secret-staff-key"}

    queue = client.get("/staff/conversations?status=human_handoff", headers=headers)
    assert queue.status_code == 200
    assert len(queue.json()["conversations"]) == 1

    reply = client.post(
        f"/staff/conversations/{cid}/reply",
        headers=headers,
        json={"reviewed_by": "Staff A", "message": "Hi Ana, assisting now.", "new_status": "active"},
    )
    assert reply.status_code == 200
    assert reply.json()["conversation"]["status"] == "active"
    assert reply.json()["message"]["sender"] == "staff"


def test_staff_payment_status_endpoint_and_filter(monkeypatch) -> None:
    """POST /staff/bookings/{id}/payment-status updates DB & filters GET /staff/bookings."""
    book_repo = FakeBookingRepository(
        packages={ACTIVE_PACKAGE_ID: active_package("500.00")}
    )
    created = booking_service.create_booking(
        make_request(
            customer_email="ana@example.com",
            event_type="wedding",
            package_id=ACTIVE_PACKAGE_ID,
            guest_count=10,
        ),
        book_repo,
        strict_contract=True,
    )
    bid = created.booking_id

    monkeypatch.setattr(staff_routes.settings, "STAFF_API_KEY", "secret-staff-key")
    monkeypatch.setattr(staff_routes, "get_booking_repository", lambda: book_repo)
    monkeypatch.setattr(staff_routes, "get_calendar_client", lambda: None)
    headers = {"X-Staff-Key": "secret-staff-key"}

    paid = client.post(
        f"/staff/bookings/{bid}/payment-status",
        headers=headers,
        json={"payment_status": "PAID", "reviewed_by": "Cashier Joy"},
    )
    assert paid.status_code == 200
    assert paid.json()["booking"]["payment_status"] == "PAID"

    only_paid = client.get("/staff/bookings?payment_status=PAID", headers=headers)
    assert only_paid.status_code == 200
    assert len(only_paid.json()["bookings"]) == 1

    only_unpaid = client.get("/staff/bookings?payment_status=UNPAID", headers=headers)
    assert only_unpaid.status_code == 200
    assert len(only_unpaid.json()["bookings"]) == 0

    unpaid = client.post(
        f"/staff/bookings/{bid}/payment-status",
        headers=headers,
        json={"payment_status": "UNPAID", "reviewed_by": "Cashier Joy"},
    )
    assert unpaid.status_code == 200
    assert unpaid.json()["booking"]["payment_status"] == "UNPAID"
