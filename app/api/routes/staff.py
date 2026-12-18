"""Staff workflow routes (Phase 4C).

Protected by `X-Staff-Key` matching `settings.STAFF_API_KEY`.
Thin routes: validate auth, delegate business decisions to `staff_service`,
and map outcomes cleanly to HTTP without leaking internals.
"""

from datetime import datetime, timezone
import hmac
import logging

from fastapi import APIRouter, Depends, HTTPException, Security
from fastapi.responses import JSONResponse, Response
from fastapi.security import APIKeyHeader

from app.core.config import settings
from app.integrations import (
    facebook_client,
    google_calendar_client,
    ms_excel_client,
    supabase_client,
)
from app.integrations.booking_repository import (
    RepositoryError,
    SupabaseBookingRepository,
)
from app.integrations.conversation_repository import ConversationRepository
from app.integrations.facebook_client import FacebookClientError
from app.integrations.google_calendar_client import GoogleCalendarClientError
from app.integrations.ms_excel_client import MsExcelGraphError
from app.models.staff import (
    StaffBookingActionResult,
    StaffBookingDecisionRequest,
    StaffConversationReplyRequest,
    StaffConversationReplyResult,
    StaffCreateDeliveryBookingRequest,
    StaffDeliveryBookingResult,
    StaffDeliveryFeeRequest,
    StaffNotFound,
    StaffPaymentStatusRequest,
    StaffValidationFailure,
)
from app.services import excel_service, reporting_service, staff_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/staff", tags=["staff"])

_staff_key_header = APIKeyHeader(name="X-Staff-Key", auto_error=False)


def require_staff_key(api_key: str | None = Security(_staff_key_header)) -> None:
    """Verify the server-side STAFF_API_KEY using timing-safe comparison."""
    if not settings.is_staff_configured():
        raise HTTPException(
            status_code=503,
            detail="Staff API key is not configured",
        )
    if not api_key or not hmac.compare_digest(api_key, settings.STAFF_API_KEY):
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing staff credentials",
        )


def get_booking_repository():
    """Build the production booking repository (monkeypatched in API tests)."""
    client = supabase_client.get_supabase_client()
    if client is None:
        return None
    return SupabaseBookingRepository(client)


def get_conversation_repository():
    """Build the production conversation repository (monkeypatched in API tests)."""
    client = supabase_client.get_supabase_client()
    if client is None:
        return None
    return ConversationRepository(client)


def get_messenger_client():
    """Build the production Facebook Messenger client (monkeypatched in tests)."""
    return facebook_client.get_facebook_client()


def get_calendar_client():
    """Build the production Google Calendar client (monkeypatched in tests)."""
    return google_calendar_client.get_calendar_client()


def get_ms_excel_client():
    """Build the production Microsoft Graph Excel client (monkeypatched in tests)."""
    return ms_excel_client.get_ms_excel_client()


def _sync_calendar_on_approve(booking: dict, repo) -> dict:
    """Best-effort Google Calendar create/update for CONFIRMED EVENT bookings."""
    if booking.get("booking_type") != "EVENT":
        return booking
    if not booking.get("event_date") or not booking.get("event_time"):
        return booking
    cal = get_calendar_client()
    if cal is None:
        return booking
    customer = repo.get_customer(booking.get("customer_id", ""))
    try:
        event_id = cal.create_or_update_event(booking, customer)
        return repo.update_booking(
            booking["id"],
            {
                "google_calendar_event_id": event_id,
                "calendar_sync_status": "SYNCED",
                "calendar_synced_at": datetime.now(timezone.utc).isoformat(),
            },
        )
    except GoogleCalendarClientError:
        logger.exception("Google Calendar sync failed on booking approval")
        try:
            return repo.update_booking(
                booking["id"], {"calendar_sync_status": "FAILED"}
            )
        except RepositoryError:
            return booking


def _sync_calendar_on_cancel(booking: dict, repo) -> dict:
    """Best-effort Google Calendar removal when a synced booking is cancelled."""
    event_id = (booking.get("google_calendar_event_id") or "").strip()
    if not event_id:
        return booking
    cal = get_calendar_client()
    if cal is None:
        return booking
    try:
        cal.cancel_event(event_id)
        return repo.update_booking(
            booking["id"],
            {
                "calendar_sync_status": "CANCELLED",
                "calendar_synced_at": datetime.now(timezone.utc).isoformat(),
            },
        )
    except GoogleCalendarClientError:
        logger.exception("Google Calendar delete failed on booking cancellation")
        return booking


def _deliver_staff_reply_to_facebook(
    conversation: dict, text: str, conv_repo
) -> None:
    """Best-effort delivery of a staff reply when the thread is on Facebook."""
    if conversation.get("channel") != "facebook":
        return
    messenger = get_messenger_client()
    if messenger is None:
        return
    customer = conv_repo.get_customer(conversation.get("customer_id", ""))
    psid = (customer or {}).get("facebook_id")
    if not psid:
        return
    try:
        messenger.send_text_message(psid, text)
    except FacebookClientError:
        logger.exception("Failed delivering staff reply to Facebook Messenger")


def _map_result(result) -> JSONResponse:
    if isinstance(result, StaffNotFound):
        return JSONResponse(
            status_code=404,
            content={"status": "not_found", "detail": result.detail},
        )
    if isinstance(result, StaffValidationFailure):
        status_code = 422
        if any(e.code == "EVENT_CAPACITY_REACHED" for e in result.errors):
            status_code = 409
        return JSONResponse(
            status_code=status_code,
            content={
                "status": "validation_error",
                "errors": [e.to_dict() for e in result.errors],
            },
        )
    if isinstance(result, StaffBookingActionResult):
        return JSONResponse(
            status_code=200,
            content={"status": "success", "booking": result.booking},
        )
    if isinstance(result, StaffConversationReplyResult):
        return JSONResponse(
            status_code=200,
            content={
                "status": "success",
                "conversation": result.conversation,
                "message": result.message,
            },
        )
    if isinstance(result, StaffDeliveryBookingResult):
        return JSONResponse(
            status_code=201,
            content={
                "status": "success",
                "booking_id": result.booking_id,
                "booking_status": result.booking_status,
                "delivery_fee": result.delivery_fee,
                "estimated_price": result.estimated_price,
                "conversation": result.conversation,
                "message": result.message,
            },
        )
    return JSONResponse(
        status_code=503,
        content={"status": "error", "detail": "Staff service unavailable."},
    )


@router.get("/bookings", dependencies=[Depends(require_staff_key)])
def list_staff_bookings(
    status: str | None = None,
    booking_type: str | None = None,
    event_date: str | None = None,
    payment_status: str | None = None,
) -> JSONResponse:
    """List bookings for staff review (filterable by status, type, date, payment)."""
    repo = get_booking_repository()
    if repo is None:
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "Staff service is not configured"},
        )
    try:
        rows = staff_service.list_bookings(
            repo,
            status=status,
            booking_type=booking_type,
            event_date=event_date,
            payment_status=payment_status,
        )
        return JSONResponse(status_code=200, content={"status": "success", "bookings": rows})
    except RepositoryError:
        logger.exception("Staff booking list failed")
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "The staff service is unavailable."},
        )


@router.get("/bookings/{booking_id}", dependencies=[Depends(require_staff_key)])
def get_staff_booking_detail(booking_id: str) -> JSONResponse:
    """Return full booking detail, customer profile, and line items."""
    repo = get_booking_repository()
    if repo is None:
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "Staff service is not configured"},
        )
    try:
        detail = staff_service.get_booking_detail(booking_id, repo)
    except RepositoryError:
        logger.exception("Staff booking detail failed")
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "The staff service is unavailable."},
        )
    if detail is None:
        return JSONResponse(
            status_code=404,
            content={"status": "not_found", "detail": "Booking not found."},
        )
    return JSONResponse(status_code=200, content={"status": "success", **detail})


@router.post("/bookings/{booking_id}/approve", dependencies=[Depends(require_staff_key)])
def approve_staff_booking(
    booking_id: str, request: StaffBookingDecisionRequest
) -> JSONResponse:
    """Approve a booking (PENDING / HUMAN_HANDOFF -> CONFIRMED)."""
    repo = get_booking_repository()
    if repo is None:
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "Staff service is not configured"},
        )
    try:
        result = staff_service.approve_booking(
            booking_id, request.reviewed_by, request.staff_notes, repo
        )
        if isinstance(result, StaffBookingActionResult):
            result.booking = _sync_calendar_on_approve(result.booking, repo)
        return _map_result(result)
    except RepositoryError:
        logger.exception("Staff booking approval failed")
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "The staff service is unavailable."},
        )


@router.post("/bookings/{booking_id}/cancel", dependencies=[Depends(require_staff_key)])
def cancel_staff_booking(
    booking_id: str, request: StaffBookingDecisionRequest
) -> JSONResponse:
    """Cancel a booking (-> CANCELLED)."""
    repo = get_booking_repository()
    if repo is None:
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "Staff service is not configured"},
        )
    try:
        result = staff_service.cancel_booking(
            booking_id, request.reviewed_by, request.staff_notes, repo
        )
        if isinstance(result, StaffBookingActionResult):
            result.booking = _sync_calendar_on_cancel(result.booking, repo)
        return _map_result(result)
    except RepositoryError:
        logger.exception("Staff booking cancellation failed")
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "The staff service is unavailable."},
        )


@router.post("/bookings/{booking_id}/complete", dependencies=[Depends(require_staff_key)])
def complete_staff_booking(
    booking_id: str, request: StaffBookingDecisionRequest
) -> JSONResponse:
    """Mark a CONFIRMED booking as COMPLETED."""
    repo = get_booking_repository()
    if repo is None:
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "Staff service is not configured"},
        )
    try:
        result = staff_service.complete_booking(
            booking_id, request.reviewed_by, request.staff_notes, repo
        )
        return _map_result(result)
    except RepositoryError:
        logger.exception("Staff booking completion failed")
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "The staff service is unavailable."},
        )


@router.post(
    "/bookings/{booking_id}/delivery-fee",
    dependencies=[Depends(require_staff_key)],
)
def confirm_staff_delivery_fee(
    booking_id: str, request: StaffDeliveryFeeRequest
) -> JSONResponse:
    """Confirm delivery fee on a DELIVERY FOOD_ORDER and recompute total."""
    repo = get_booking_repository()
    if repo is None:
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "Staff service is not configured"},
        )
    try:
        result = staff_service.confirm_delivery_fee(
            booking_id,
            request.delivery_fee,
            request.reviewed_by,
            request.staff_notes,
            repo,
        )
        return _map_result(result)
    except RepositoryError:
        logger.exception("Staff delivery fee update failed")
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "The staff service is unavailable."},
        )


@router.post(
    "/bookings/{booking_id}/payment-status",
    dependencies=[Depends(require_staff_key)],
)
def update_staff_payment_status(
    booking_id: str, request: StaffPaymentStatusRequest
) -> JSONResponse:
    """Update booking payment status (UNPAID / PARTIAL / PAID / PENDING / REFUNDED)."""
    repo = get_booking_repository()
    if repo is None:
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "Staff service is not configured"},
        )
    try:
        result = staff_service.update_payment_status(
            booking_id,
            request.payment_status,
            request.reviewed_by,
            request.staff_notes,
            repo,
        )
        if isinstance(result, StaffBookingActionResult) and (
            result.booking.get("google_calendar_event_id") or ""
        ).strip():
            result.booking = _sync_calendar_on_approve(result.booking, repo)
        return _map_result(result)
    except RepositoryError:
        logger.exception("Staff payment status update failed")
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "The staff service is unavailable."},
        )


@router.get("/conversations", dependencies=[Depends(require_staff_key)])
def list_staff_conversations(status: str | None = None) -> JSONResponse:
    """List conversations (filterable by status, e.g. human_handoff)."""
    repo = get_conversation_repository()
    if repo is None:
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "Staff service is not configured"},
        )
    try:
        rows = staff_service.list_conversations(repo, status=status)
        return JSONResponse(
            status_code=200, content={"status": "success", "conversations": rows}
        )
    except RepositoryError:
        logger.exception("Staff conversation list failed")
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "The staff service is unavailable."},
        )


@router.post(
    "/conversations/{conversation_id}/reply",
    dependencies=[Depends(require_staff_key)],
)
def reply_staff_conversation(
    conversation_id: str, request: StaffConversationReplyRequest
) -> JSONResponse:
    """Post a staff reply message and optionally transition conversation status."""
    repo = get_conversation_repository()
    if repo is None:
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "Staff service is not configured"},
        )
    try:
        result = staff_service.reply_to_conversation(
            conversation_id,
            request.reviewed_by,
            request.message,
            request.new_status,
            repo,
        )
        if isinstance(result, StaffConversationReplyResult):
            _deliver_staff_reply_to_facebook(
                result.conversation, result.message.get("message", ""), repo
            )
        return _map_result(result)
    except RepositoryError:
        logger.exception("Staff conversation reply failed")
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "The staff service is unavailable."},
        )


@router.post(
    "/conversations/{conversation_id}/delivery-booking",
    dependencies=[Depends(require_staff_key)],
)
def create_staff_delivery_booking(
    conversation_id: str, request: StaffCreateDeliveryBookingRequest
) -> JSONResponse:
    """Create a DELIVERY booking from a handoff conversation draft with staff fee."""
    conv_repo = get_conversation_repository()
    book_repo = get_booking_repository()
    if conv_repo is None or book_repo is None:
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "Staff service is not configured"},
        )
    try:
        result = staff_service.create_delivery_booking_from_draft(
            conversation_id, request, conv_repo, book_repo
        )
        if isinstance(result, StaffDeliveryBookingResult):
            _deliver_staff_reply_to_facebook(
                result.conversation, result.message.get("message", ""), conv_repo
            )
        return _map_result(result)
    except RepositoryError:
        logger.exception("Staff delivery booking creation failed")
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "The staff service is unavailable."},
        )


@router.post(
    "/bookings/{booking_id}/calendar-sync",
    dependencies=[Depends(require_staff_key)],
)
def sync_booking_to_calendar(booking_id: str) -> JSONResponse:
    """Explicitly sync a CONFIRMED EVENT booking to Google Calendar."""
    repo = get_booking_repository()
    if repo is None:
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "Staff service is not configured"},
        )
    cal = get_calendar_client()
    if cal is None:
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "Google Calendar is not configured"},
        )
    try:
        booking = repo.get_booking(booking_id)
        if booking is None:
            return JSONResponse(
                status_code=404,
                content={"status": "not_found", "detail": "Booking not found."},
            )
        if booking.get("status") != "CONFIRMED" or booking.get("booking_type") != "EVENT":
            return JSONResponse(
                status_code=422,
                content={
                    "status": "validation_error",
                    "errors": [
                        {
                            "field": "booking",
                            "code": "CALENDAR_SYNC_REQUIRES_CONFIRMED_EVENT",
                            "message": "Only CONFIRMED EVENT bookings can be synced to Google Calendar.",
                        }
                    ],
                },
            )
        customer = repo.get_customer(booking.get("customer_id", ""))
        event_id = cal.create_or_update_event(booking, customer)
        updated = repo.update_booking(
            booking_id,
            {
                "google_calendar_event_id": event_id,
                "calendar_sync_status": "SYNCED",
                "calendar_synced_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        return JSONResponse(
            status_code=200,
            content={"status": "success", "booking": updated},
        )
    except GoogleCalendarClientError:
        logger.exception("Manual Google Calendar sync failed")
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "Google Calendar sync failed."},
        )
    except RepositoryError:
        logger.exception("Booking lookup failed during Calendar sync")
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "The staff service is unavailable."},
        )


@router.get("/reports/summary", dependencies=[Depends(require_staff_key)])
def get_staff_summary_report(
    date_from: str | None = None,
    date_to: str | None = None,
) -> JSONResponse:
    """Return deterministic Decimal-safe business report metrics."""
    book_repo = get_booking_repository()
    conv_repo = get_conversation_repository()
    if book_repo is None or conv_repo is None:
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "Staff service is not configured"},
        )
    try:
        report = reporting_service.build_summary_report(
            book_repo, conv_repo, date_from=date_from, date_to=date_to
        )
        return JSONResponse(
            status_code=200,
            content={"status": "success", "report": report},
        )
    except ValueError:
        return JSONResponse(
            status_code=422,
            content={
                "status": "validation_error",
                "errors": [
                    {
                        "field": "date_range",
                        "code": "INVALID_DATE_RANGE",
                        "message": "Dates must be in YYYY-MM-DD format.",
                    }
                ],
            },
        )
    except RepositoryError:
        logger.exception("Staff summary report failed")
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "The staff service is unavailable."},
        )


@router.get("/exports/bookings.xlsx", dependencies=[Depends(require_staff_key)])
def export_bookings_excel(
    status: str | None = None,
    booking_type: str | None = None,
    payment_status: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
):
    """Download a formatted multi-sheet `.xlsx` Excel workbook of bookings."""
    book_repo = get_booking_repository()
    conv_repo = get_conversation_repository()
    if book_repo is None or conv_repo is None:
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "Staff service is not configured"},
        )
    try:
        content = excel_service.build_bookings_workbook(
            book_repo,
            conv_repo,
            status=status,
            booking_type=booking_type,
            payment_status=payment_status,
            date_from=date_from,
            date_to=date_to,
        )
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": 'attachment; filename="especialty-bookings.xlsx"'
            },
        )
    except ValueError:
        return JSONResponse(
            status_code=422,
            content={
                "status": "validation_error",
                "errors": [
                    {
                        "field": "date_range",
                        "code": "INVALID_DATE_RANGE",
                        "message": "Dates must be in YYYY-MM-DD format.",
                    }
                ],
            },
        )
    except RepositoryError:
        logger.exception("Excel workbook export failed")
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "The staff service is unavailable."},
        )


@router.post("/exports/excel-sync", dependencies=[Depends(require_staff_key)])
def sync_bookings_to_excel_online(
    status: str | None = None,
    payment_status: str | None = None,
) -> JSONResponse:
    """Push booking rows to an optional Microsoft Graph Excel Online table."""
    book_repo = get_booking_repository()
    if book_repo is None:
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "Staff service is not configured"},
        )
    ms_client = get_ms_excel_client()
    if ms_client is None:
        return JSONResponse(
            status_code=503,
            content={
                "status": "error",
                "detail": "Microsoft Graph Excel is not configured",
            },
        )
    try:
        bookings = book_repo.list_bookings(
            status=(status or "").strip().upper() or None,
            payment_status=(payment_status or "").strip().upper() or None,
        )
        customers = {
            c["id"]: c for c in book_repo.list_all_customers() if c.get("id")
        }
        rows_added = ms_client.append_booking_rows(bookings, customers)
        return JSONResponse(
            status_code=200,
            content={"status": "success", "rows_synced": rows_added},
        )
    except MsExcelGraphError:
        logger.exception("Microsoft Graph Excel sync failed")
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "Microsoft Graph Excel sync failed."},
        )
    except RepositoryError:
        logger.exception("Booking lookup failed during Excel sync")
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "The staff service is unavailable."},
        )
