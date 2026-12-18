"""Microsoft Excel (.xlsx) staff workbook export (Phase 4E).

Generates an `.xlsx` workbook from Supabase/PostgreSQL records so staff
have clean spreadsheet visibility without making Excel the source of truth.
"""

import io

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from app.services import reporting_service

_HEADER_FONT = Font(bold=True, color="FFFFFF")
_HEADER_FILL = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")


def _style_header(sheet) -> None:
    for cell in sheet[1]:
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
    sheet.freeze_panes = "A2"


def build_bookings_workbook(
    booking_repo,
    conversation_repo,
    *,
    status: str | None = None,
    booking_type: str | None = None,
    payment_status: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
) -> bytes:
    """Build a 3-sheet `.xlsx` workbook (`Bookings`, `Booking Items`, `Summary`)."""
    clean_status = (status or "").strip().upper() or None
    clean_type = (booking_type or "").strip().upper() or None
    clean_payment = (payment_status or "").strip().upper() or None

    raw_bookings = booking_repo.list_bookings(
        status=clean_status,
        booking_type=clean_type,
        payment_status=clean_payment,
    )
    bookings = [
        b
        for b in raw_bookings
        if reporting_service._in_date_range(b, date_from, date_to)
    ]
    customers = {
        c["id"]: c for c in booking_repo.list_all_customers() if c.get("id")
    }
    packages = {
        p["id"]: p for p in booking_repo.list_all_packages() if p.get("id")
    }
    booking_ids = {b["id"] for b in bookings if b.get("id")}
    items = [
        item
        for item in booking_repo.list_all_booking_items()
        if item.get("booking_id") in booking_ids
    ]
    summary = reporting_service.build_summary_report(
        booking_repo,
        conversation_repo,
        date_from=date_from,
        date_to=date_to,
    )

    wb = Workbook()

    # -- Sheet 1: Bookings ----------------------------------------------------
    ws_bookings = wb.active
    ws_bookings.title = "Bookings"
    ws_bookings.append(
        [
            "Booking ID",
            "Created At",
            "Booking Type",
            "Service Type",
            "Event Type",
            "Event Date",
            "Event Time",
            "Event Location",
            "Guest Count",
            "Package",
            "Fulfillment",
            "Delivery Address",
            "Delivery Fee",
            "Delivery Fee Status",
            "Estimated Price",
            "Status",
            "Payment Status",
            "Customer Name",
            "Customer Phone",
            "Customer Email",
            "Reviewed By",
            "Reviewed At",
            "Calendar Sync Status",
            "Special Requests",
        ]
    )
    _style_header(ws_bookings)

    for b in bookings:
        cust = customers.get(b.get("customer_id"), {})
        pkg = packages.get(b.get("package_id"), {})
        ws_bookings.append(
            [
                str(b.get("id") or ""),
                str(b.get("created_at") or ""),
                str(b.get("booking_type") or ""),
                str(b.get("service_type") or ""),
                str(b.get("event_type") or ""),
                str(b.get("event_date") or ""),
                str(b.get("event_time") or ""),
                str(b.get("event_location") or ""),
                b.get("guest_count"),
                str(pkg.get("name") or ""),
                str(b.get("fulfillment_method") or ""),
                str(b.get("delivery_address") or ""),
                str(b.get("delivery_fee") or ""),
                str(b.get("delivery_fee_status") or ""),
                str(b.get("estimated_price") or ""),
                str(b.get("status") or ""),
                str(b.get("payment_status") or ""),
                str(cust.get("name") or ""),
                str(cust.get("phone") or ""),
                str(cust.get("email") or ""),
                str(b.get("reviewed_by") or ""),
                str(b.get("reviewed_at") or ""),
                str(b.get("calendar_sync_status") or "NOT_SYNCED"),
                str(b.get("special_requests") or ""),
            ]
        )

    # -- Sheet 2: Booking Items -----------------------------------------------
    ws_items = wb.create_sheet("Booking Items")
    ws_items.append(
        ["Booking ID", "Item Name", "Quantity", "Unit Price", "Subtotal"]
    )
    _style_header(ws_items)
    for item in items:
        ws_items.append(
            [
                str(item.get("booking_id") or ""),
                str(item.get("item_name") or ""),
                item.get("quantity"),
                str(item.get("unit_price") or ""),
                str(item.get("subtotal") or ""),
            ]
        )

    # -- Sheet 3: Summary -----------------------------------------------------
    ws_summary = wb.create_sheet("Summary")
    ws_summary.append(["Metric", "Value"])
    _style_header(ws_summary)
    ws_summary.append(["Total Bookings", summary["total_bookings"]])
    ws_summary.append(["Confirmed Revenue", summary["confirmed_revenue"]])
    ws_summary.append(["Paid Revenue", summary["paid_revenue"]])
    ws_summary.append(["Pending Pipeline Value", summary["pending_pipeline_value"]])
    ws_summary.append(
        ["Active Handoff Conversations", summary["active_handoff_conversations"]]
    )
    for k, v in summary["counts_by_status"].items():
        ws_summary.append([f"Status: {k}", v])
    for k, v in summary["counts_by_payment_status"].items():
        ws_summary.append([f"Payment: {k}", v])
    for k, v in summary["counts_by_type"].items():
        ws_summary.append([f"Type: {k}", v])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
