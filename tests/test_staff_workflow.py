"""Unit tests for Phase 4C staff workflow service."""

from decimal import Decimal

from app.models.staff import (
    StaffBookingActionResult,
    StaffConversationReplyResult,
    StaffCreateDeliveryBookingRequest,
    StaffDeliveryBookingResult,
    StaffNotFound,
    StaffValidationFailure,
)
from app.services import booking_service, conversation_manager, staff_service
from tests.conversation_fakes import FakeConversationRepository
from tests.fakes import ACTIVE_PACKAGE_ID, FakeBookingRepository, active_package, make_food_order_request, make_request


def test_approve_cancel_and_complete_booking_transitions() -> None:
    """PENDING -> CONFIRMED -> COMPLETED; CANCELLED is terminal."""
    repo = FakeBookingRepository(
        packages={ACTIVE_PACKAGE_ID: active_package("500.00")}
    )
    created = booking_service.create_booking(
        make_request(
            customer_email="ana@example.com",
            event_type="wedding",
            package_id=ACTIVE_PACKAGE_ID,
            guest_count=10,
        ),
        repo,
        strict_contract=True,
    )
    bid = created.booking_id

    approved = staff_service.approve_booking(bid, "Chef Marco", "Deposit verified", repo)
    assert isinstance(approved, StaffBookingActionResult)
    assert approved.booking["status"] == "CONFIRMED"
    assert approved.booking["reviewed_by"] == "Chef Marco"
    assert approved.booking["reviewed_at"]

    completed = staff_service.complete_booking(bid, "Chef Marco", None, repo)
    assert isinstance(completed, StaffBookingActionResult)
    assert completed.booking["status"] == "COMPLETED"

    # Terminal state cannot be cancelled or approved again.
    bad_cancel = staff_service.cancel_booking(bid, "Chef Marco", None, repo)
    assert isinstance(bad_cancel, StaffValidationFailure)
    assert bad_cancel.errors[0].code == "INVALID_BOOKING_TRANSITION"


def test_delivery_order_requires_confirmed_delivery_fee_before_approval() -> None:
    """DELIVERY FOOD_ORDER cannot be approved until staff sets delivery_fee."""
    repo = FakeBookingRepository()
    created = booking_service.create_booking(
        make_food_order_request(
            customer_email="ana@example.com",
            fulfillment_method="DELIVERY",
            delivery_address="45 Maple Street",
            booking_items=[
                {"item_name": "Chicken Tray", "quantity": 2, "unit_price": "650.00"}
            ],
        ),
        repo,
        strict_contract=True,
    )
    bid = created.booking_id

    blocked = staff_service.approve_booking(bid, "Staff A", None, repo)
    assert isinstance(blocked, StaffValidationFailure)
    assert blocked.errors[0].code == "DELIVERY_FEE_REQUIRED"

    # Recomputes items (1300.00) + fee (150.00) = 1450.00, idempotent on re-update
    fee_res = staff_service.confirm_delivery_fee(bid, Decimal("150.00"), "Staff A", "Zone 2", repo)
    assert isinstance(fee_res, StaffBookingActionResult)
    assert fee_res.booking["delivery_fee"] == "150.00"
    assert fee_res.booking["delivery_fee_status"] == "CONFIRMED"
    assert fee_res.booking["estimated_price"] == "1450.00"

    fee_res2 = staff_service.confirm_delivery_fee(bid, Decimal("200.00"), "Staff A", None, repo)
    assert fee_res2.booking["estimated_price"] == "1500.00"

    approved = staff_service.approve_booking(bid, "Staff A", None, repo)
    assert isinstance(approved, StaffBookingActionResult)
    assert approved.booking["status"] == "CONFIRMED"


def test_staff_reply_and_delivery_booking_from_handoff_draft() -> None:
    """Staff can resolve a DELIVERY human_handoff draft into a PENDING booking."""
    conv_repo = FakeConversationRepository()
    book_repo = FakeBookingRepository()
    msg_res = conversation_manager.handle_customer_message(
        "Liza Reyes",
        "+639199998888",
        "liza@example.com",
        "local_test",
        "Deliver 2 Chicken Trays to 45 Maple Street",
        conv_repo,
    )
    cid = msg_res.conversation_id
    conv_repo.update_conversation_status(cid, "human_handoff")
    conv_repo.upsert_draft(
        cid,
        {
            "intent": "ORDER_FOOD",
            "booking_type": "FOOD_ORDER",
            "service_type": "food_trays",
            "draft_data": {
                "customer_name": "Liza Reyes",
                "customer_phone": "+639199998888",
                "customer_email": "liza@example.com",
                "fulfillment_method": "DELIVERY",
                "delivery_address": "45 Maple Street",
                "food_items": [
                    {"item_name": "Chicken Tray", "quantity": 2, "unit_price": "650.00"}
                ],
            },
            "confirmation_status": "NONE",
            "shown_summary_hash": None,
            "clarification_failures": 0,
            "created_booking_id": None,
        },
    )

    result = staff_service.create_delivery_booking_from_draft(
        cid,
        StaffCreateDeliveryBookingRequest(
            delivery_fee=Decimal("120.00"),
            reviewed_by="Staff B",
            staff_notes="Lalamove quote",
        ),
        conv_repo,
        book_repo,
    )
    assert isinstance(result, StaffDeliveryBookingResult)
    assert result.booking_status == "PENDING"
    assert result.delivery_fee == "120.00"
    assert result.estimated_price == "1420.00"
    assert result.conversation["status"] == "active"
    assert result.message["sender"] == "staff"

    # Duplicate creation blocked
    dup = staff_service.create_delivery_booking_from_draft(
        cid,
        StaffCreateDeliveryBookingRequest(delivery_fee=Decimal("120.00"), reviewed_by="Staff B"),
        conv_repo,
        book_repo,
    )
    assert isinstance(dup, StaffValidationFailure)
    assert dup.errors[0].code == "BOOKING_ALREADY_CREATED"


def test_staff_reply_to_conversation_and_not_found() -> None:
    """Staff reply stores sender='staff'; missing IDs return StaffNotFound."""
    conv_repo = FakeConversationRepository()
    msg_res = conversation_manager.handle_customer_message(
        "Ana", "+10000000001", "", "local_test", "Need help", conv_repo
    )
    cid = msg_res.conversation_id
    conv_repo.update_conversation_status(cid, "human_handoff")

    reply = staff_service.reply_to_conversation(
        cid, "Staff C", "We can accommodate your custom menu!", "active", conv_repo
    )
    assert isinstance(reply, StaffConversationReplyResult)
    assert reply.conversation["status"] == "active"
    assert reply.message["sender"] == "staff"

    assert isinstance(
        staff_service.approve_booking("missing", "Staff C", None, FakeBookingRepository()),
        StaffNotFound,
    )


def test_update_payment_status_transitions_and_validation() -> None:
    """Staff can mark bookings PAID/UNPAID; invalid statuses and cancelled->PAID fail."""
    repo = FakeBookingRepository(
        packages={ACTIVE_PACKAGE_ID: active_package("500.00")}
    )
    created = booking_service.create_booking(
        make_request(
            customer_email="ana@example.com",
            event_type="wedding",
            package_id=ACTIVE_PACKAGE_ID,
            guest_count=10,
        ),
        repo,
        strict_contract=True,
    )
    bid = created.booking_id

    paid = staff_service.update_payment_status(
        bid, "paid", "Cashier Joy", "GCash ref 123", repo
    )
    assert isinstance(paid, StaffBookingActionResult)
    assert paid.booking["payment_status"] == "PAID"
    assert paid.booking["reviewed_by"] == "Cashier Joy"
    assert paid.booking["staff_notes"] == "GCash ref 123"

    unpaid = staff_service.update_payment_status(bid, "UNPAID", "Cashier Joy", None, repo)
    assert isinstance(unpaid, StaffBookingActionResult)
    assert unpaid.booking["payment_status"] == "UNPAID"

    invalid = staff_service.update_payment_status(bid, "FREE", "Cashier Joy", None, repo)
    assert isinstance(invalid, StaffValidationFailure)
    assert invalid.errors[0].code == "INVALID_PAYMENT_STATUS"

    staff_service.cancel_booking(bid, "Manager", None, repo)
    cancelled_paid = staff_service.update_payment_status(
        bid, "PAID", "Cashier Joy", None, repo
    )
    assert isinstance(cancelled_paid, StaffValidationFailure)
    assert cancelled_paid.errors[0].code == "INVALID_PAYMENT_TRANSITION"
