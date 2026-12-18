"""Tests for Phase 4E: Google Calendar sync, Excel export, and reporting."""

import io

from fastapi.testclient import TestClient
from openpyxl import load_workbook
import pytest

from app.api.routes import staff as staff_routes
from app.integrations import ms_excel_client
from app.integrations.google_calendar_client import (
    GoogleCalendarClientError,
    build_calendar_event_payload,
)
from app.integrations.ms_excel_client import MsExcelGraphClient, MsExcelGraphError
from app.main import app
from app.services import booking_service, conversation_manager, staff_service
from tests.conversation_fakes import FakeConversationRepository
from tests.fakes import (
    ACTIVE_PACKAGE_ID,
    FakeBookingRepository,
    active_package,
    make_food_order_request,
    make_request,
)

client = TestClient(app)


class FakeCalendar:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.created: list[str] = []
        self.cancelled: list[str] = []

    def create_or_update_event(self, booking: dict, customer: dict | None) -> str:
        if self.fail:
            raise GoogleCalendarClientError("Calendar down")
        self.created.append(booking["id"])
        return booking.get("google_calendar_event_id") or f"cal-evt-{booking['id']}"

    def cancel_event(self, event_id: str) -> None:
        if self.fail:
            raise GoogleCalendarClientError("Calendar down")
        self.cancelled.append(event_id)


def test_build_calendar_event_payload_formats_start_end_and_summary() -> None:
    """Calendar event payload computes end time and includes booking metadata."""
    payload = build_calendar_event_payload(
        {
            "id": "b-1",
            "status": "CONFIRMED",
            "event_type": "wedding",
            "service_type": "catering",
            "event_date": "2026-12-20",
            "event_time": "18:00:00",
            "event_location": "Grand Hall",
            "guest_count": 50,
            "estimated_price": "25000.00",
        },
        {"name": "Ana Lopez", "phone": "+10000000001", "email": "ana@example.com"},
        timezone_name="Asia/Manila",
        duration_hours=4,
    )
    assert payload["summary"] == "Especialty: wedding - Ana Lopez"
    assert payload["location"] == "Grand Hall"
    assert payload["start"] == {"dateTime": "2026-12-20T18:00:00", "timeZone": "Asia/Manila"}
    assert payload["end"] == {"dateTime": "2026-12-20T22:00:00", "timeZone": "Asia/Manila"}


def test_staff_approve_and_cancel_sync_google_calendar(monkeypatch) -> None:
    """Approving CONFIRMED EVENT syncs to Calendar; cancelling removes event."""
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
    cal = FakeCalendar()

    monkeypatch.setattr(staff_routes.settings, "STAFF_API_KEY", "staff-key")
    monkeypatch.setattr(staff_routes, "get_booking_repository", lambda: book_repo)
    monkeypatch.setattr(staff_routes, "get_calendar_client", lambda: cal)
    headers = {"X-Staff-Key": "staff-key"}

    r_approve = client.post(
        f"/staff/bookings/{bid}/approve",
        headers=headers,
        json={"reviewed_by": "Chef Marco"},
    )
    assert r_approve.status_code == 200
    b = r_approve.json()["booking"]
    assert b["status"] == "CONFIRMED"
    assert b["calendar_sync_status"] == "SYNCED"
    assert b["google_calendar_event_id"] == f"cal-evt-{bid}"
    assert cal.created == [bid]

    r_cancel = client.post(
        f"/staff/bookings/{bid}/cancel",
        headers=headers,
        json={"reviewed_by": "Chef Marco"},
    )
    assert r_cancel.status_code == 200
    b2 = r_cancel.json()["booking"]
    assert b2["status"] == "CANCELLED"
    assert b2["calendar_sync_status"] == "CANCELLED"
    assert cal.cancelled == [f"cal-evt-{bid}"]


def test_calendar_failure_does_not_block_authoritative_confirmation(monkeypatch) -> None:
    """Calendar failure sets FAILED sync status without failing PostgreSQL approval."""
    book_repo = FakeBookingRepository(
        packages={ACTIVE_PACKAGE_ID: active_package("500.00")}
    )
    created = booking_service.create_booking(
        make_request(
            customer_email="ana@example.com",
            event_type="birthday",
            package_id=ACTIVE_PACKAGE_ID,
            guest_count=10,
        ),
        book_repo,
        strict_contract=True,
    )
    bid = created.booking_id

    monkeypatch.setattr(staff_routes.settings, "STAFF_API_KEY", "staff-key")
    monkeypatch.setattr(staff_routes, "get_booking_repository", lambda: book_repo)
    monkeypatch.setattr(staff_routes, "get_calendar_client", lambda: FakeCalendar(fail=True))

    res = client.post(
        f"/staff/bookings/{bid}/approve",
        headers={"X-Staff-Key": "staff-key"},
        json={"reviewed_by": "Chef Marco"},
    )
    assert res.status_code == 200
    assert res.json()["booking"]["status"] == "CONFIRMED"
    assert res.json()["booking"]["calendar_sync_status"] == "FAILED"


def test_reporting_summary_and_excel_workbook_export(monkeypatch) -> None:
    """GET /staff/reports/summary & /staff/exports/bookings.xlsx compute accurate metrics."""
    book_repo = FakeBookingRepository(
        packages={ACTIVE_PACKAGE_ID: active_package("500.00")}
    )
    conv_repo = FakeConversationRepository()

    # 1. Confirmed EVENT (10 x 500 = 5000.00)
    ev = booking_service.create_booking(
        make_request(
            customer_email="ana@example.com",
            event_type="wedding",
            event_date="2030-06-15",
            package_id=ACTIVE_PACKAGE_ID,
            guest_count=10,
        ),
        book_repo,
        strict_contract=True,
    )
    staff_service.approve_booking(ev.booking_id, "Manager", None, book_repo)

    # 2. Pending FOOD_ORDER (2 x 650 = 1300.00)
    booking_service.create_booking(
        make_food_order_request(
            customer_phone="+10000000002",
            customer_email="bob@example.com",
            fulfillment_method="PICKUP",
            booking_items=[
                {"item_name": "Chicken Tray", "quantity": 2, "unit_price": "650.00"}
            ],
        ),
        book_repo,
        strict_contract=True,
    )

    # 3. One human_handoff conversation
    m = conversation_manager.handle_customer_message(
        "Carl", "+10000000003", "", "local_test", "Need custom quote", conv_repo
    )
    conv_repo.update_conversation_status(m.conversation_id, "human_handoff")

    monkeypatch.setattr(staff_routes.settings, "STAFF_API_KEY", "staff-key")
    monkeypatch.setattr(staff_routes, "get_booking_repository", lambda: book_repo)
    monkeypatch.setattr(staff_routes, "get_conversation_repository", lambda: conv_repo)
    headers = {"X-Staff-Key": "staff-key"}

    rep = client.get("/staff/reports/summary", headers=headers)
    assert rep.status_code == 200
    data = rep.json()["report"]
    assert data["total_bookings"] == 2
    assert data["confirmed_revenue"] == "5000.00"
    assert data["pending_pipeline_value"] == "1300.00"
    assert data["counts_by_status"]["CONFIRMED"] == 1
    assert data["counts_by_status"]["PENDING"] == 1
    assert data["counts_by_type"] == {"EVENT": 1, "FOOD_ORDER": 1}
    assert data["active_handoff_conversations"] == 1
    assert data["popular_packages"][0]["package_name"] == "Fiesta Package"

    xlsx_resp = client.get("/staff/exports/bookings.xlsx", headers=headers)
    assert xlsx_resp.status_code == 200
    assert (
        xlsx_resp.headers["content-type"]
        == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    wb = load_workbook(io.BytesIO(xlsx_resp.content))
    assert wb.sheetnames == ["Bookings", "Booking Items", "Summary"]
    assert wb["Bookings"].max_row == 3  # 1 header + 2 bookings
    assert wb["Booking Items"].max_row == 2  # 1 header + 1 food item
    summary_rows = {row[0]: row[1] for row in wb["Summary"].iter_rows(values_only=True)}
    assert summary_rows["Confirmed Revenue"] == "5000.00"
    assert summary_rows["Paid Revenue"] == "0.00"
    assert data["paid_revenue"] == "0.00"
    assert data["counts_by_payment_status"]["UNPAID"] == 2

    # Marking the confirmed event PAID syncs reporting summary and Excel Summary sheet
    staff_service.update_payment_status(ev.booking_id, "PAID", "Manager", None, book_repo)
    rep_paid = client.get("/staff/reports/summary", headers=headers)
    assert rep_paid.status_code == 200
    paid_data = rep_paid.json()["report"]
    assert paid_data["paid_revenue"] == "5000.00"
    assert paid_data["counts_by_payment_status"]["PAID"] == 1

    xlsx_paid = client.get("/staff/exports/bookings.xlsx?payment_status=PAID", headers=headers)
    assert xlsx_paid.status_code == 200
    wb_paid = load_workbook(io.BytesIO(xlsx_paid.content))
    assert wb_paid["Bookings"].max_row == 2  # 1 header + 1 PAID booking
    paid_summary = {row[0]: row[1] for row in wb_paid["Summary"].iter_rows(values_only=True)}
    assert paid_summary["Paid Revenue"] == "5000.00"


def test_ms_excel_graph_client_and_endpoint(monkeypatch) -> None:
    """MsExcelGraphClient masks token on errors; endpoint returns 503 when unconfigured."""
    monkeypatch.setattr(staff_routes.settings, "STAFF_API_KEY", "staff-key")
    monkeypatch.setattr(staff_routes, "get_booking_repository", lambda: FakeBookingRepository())
    monkeypatch.setattr(staff_routes, "get_ms_excel_client", lambda: None)

    r_unconf = client.post(
        "/staff/exports/excel-sync", headers={"X-Staff-Key": "staff-key"}
    )
    assert r_unconf.status_code == 503

    class FakeResp:
        status_code = 403

    monkeypatch.setattr(ms_excel_client.httpx, "post", lambda *a, **kw: FakeResp())
    ms = MsExcelGraphClient(
        access_token="secret-ms-token",
        drive_id="drv-1",
        item_id="itm-1",
    )
    with pytest.raises(MsExcelGraphError) as exc_info:
        ms.append_booking_rows([{"id": "b1", "customer_id": "c1"}], {})
    assert "secret-ms-token" not in str(exc_info.value)


def test_payment_status_update_resyncs_calendar_and_payload(monkeypatch) -> None:
    """Marking a synced EVENT as PAID updates Calendar event description."""
    book_repo = FakeBookingRepository(
        packages={ACTIVE_PACKAGE_ID: active_package("500.00")}
    )
    ev = booking_service.create_booking(
        make_request(
            customer_email="ana@example.com",
            event_type="wedding",
            event_date="2030-06-15",
            package_id=ACTIVE_PACKAGE_ID,
            guest_count=10,
        ),
        book_repo,
        strict_contract=True,
    )
    cal = FakeCalendar()
    monkeypatch.setattr(staff_routes.settings, "STAFF_API_KEY", "staff-key")
    monkeypatch.setattr(staff_routes, "get_booking_repository", lambda: book_repo)
    monkeypatch.setattr(staff_routes, "get_calendar_client", lambda: cal)
    headers = {"X-Staff-Key": "staff-key"}

    app_resp = client.post(
        f"/staff/bookings/{ev.booking_id}/approve",
        headers=headers,
        json={"reviewed_by": "Manager"},
    )
    assert app_resp.status_code == 200
    assert len(cal.created) == 1

    pay_resp = client.post(
        f"/staff/bookings/{ev.booking_id}/payment-status",
        headers=headers,
        json={"payment_status": "PAID", "reviewed_by": "Cashier Joy"},
    )
    assert pay_resp.status_code == 200
    assert pay_resp.json()["booking"]["payment_status"] == "PAID"
    assert len(cal.created) == 2

    payload = build_calendar_event_payload(pay_resp.json()["booking"], None)
    assert "Payment Status: PAID" in payload["description"]
