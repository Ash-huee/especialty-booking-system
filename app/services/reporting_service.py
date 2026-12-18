"""Deterministic business reporting service (Phase 4E).

Computes operational metrics directly from Supabase/PostgreSQL rows using
Python `Decimal` arithmetic (never floats).
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal

from app.services import pricing_service

ALL_STATUSES = (
    "PENDING",
    "AWAITING_CONFIRMATION",
    "CONFIRMED",
    "CANCELLED",
    "COMPLETED",
    "HUMAN_HANDOFF",
)

ALL_PAYMENT_STATUSES = (
    "UNPAID",
    "PENDING",
    "PARTIAL",
    "PAID",
    "REFUNDED",
)


def _in_date_range(
    booking: dict, date_from: str | None, date_to: str | None
) -> bool:
    """Filter using event_date when present, else created_at YYYY-MM-DD prefix."""
    if not date_from and not date_to:
        return True
    raw_day = booking.get("event_date") or str(booking.get("created_at") or "")[:10]
    if not raw_day:
        return False
    try:
        day = date.fromisoformat(str(raw_day)[:10])
    except ValueError:
        return False
    if date_from and day < date.fromisoformat(date_from):
        return False
    if date_to and day > date.fromisoformat(date_to):
        return False
    return True


def build_summary_report(
    booking_repo,
    conversation_repo,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
) -> dict:
    """Compute a complete Decimal-safe operational summary from persisted data."""
    all_bookings = booking_repo.list_bookings()
    bookings = [
        b for b in all_bookings if _in_date_range(b, date_from, date_to)
    ]
    packages = {p["id"]: p for p in booking_repo.list_all_packages() if p.get("id")}
    handoff_convs = conversation_repo.list_conversations(status="human_handoff")

    counts_by_status = {s: 0 for s in ALL_STATUSES}
    counts_by_payment_status = {p: 0 for p in ALL_PAYMENT_STATUSES}
    counts_by_type = {"EVENT": 0, "FOOD_ORDER": 0}
    confirmed_revenue = Decimal("0.00")
    paid_revenue = Decimal("0.00")
    pending_pipeline = Decimal("0.00")
    daily_buckets: dict[str, dict[str, int]] = defaultdict(
        lambda: {"event_count": 0, "food_order_count": 0, "total_count": 0}
    )
    package_stats: dict[str, dict] = {}

    for b in bookings:
        status = (b.get("status") or "PENDING").upper()
        counts_by_status[status] = counts_by_status.get(status, 0) + 1

        pay_status = (b.get("payment_status") or "UNPAID").upper()
        counts_by_payment_status[pay_status] = (
            counts_by_payment_status.get(pay_status, 0) + 1
        )

        btype = (b.get("booking_type") or "").upper()
        if btype in counts_by_type:
            counts_by_type[btype] += 1

        raw_price = b.get("estimated_price")
        price_dec = Decimal("0.00")
        if raw_price is not None:
            try:
                price_dec = pricing_service.money(pricing_service.to_decimal(raw_price))
            except ValueError:
                price_dec = Decimal("0.00")

        if status in {"CONFIRMED", "COMPLETED"}:
            confirmed_revenue += price_dec
        elif status in {"PENDING", "AWAITING_CONFIRMATION", "HUMAN_HANDOFF"}:
            pending_pipeline += price_dec
        if pay_status == "PAID" and status != "CANCELLED":
            paid_revenue += price_dec

        day_key = str(b.get("event_date") or str(b.get("created_at") or "")[:10] or "unknown")
        bucket = daily_buckets[day_key]
        bucket["total_count"] += 1
        if btype == "EVENT":
            bucket["event_count"] += 1
        elif btype == "FOOD_ORDER":
            bucket["food_order_count"] += 1

        pkg_id = b.get("package_id")
        if pkg_id and status != "CANCELLED":
            pkg = packages.get(pkg_id, {})
            stat = package_stats.setdefault(
                pkg_id,
                {
                    "package_id": pkg_id,
                    "package_name": pkg.get("name") or "Unknown Package",
                    "booking_count": 0,
                    "total_guests": 0,
                    "revenue": Decimal("0.00"),
                },
            )
            stat["booking_count"] += 1
            stat["total_guests"] += int(b.get("guest_count") or 0)
            if status in {"CONFIRMED", "COMPLETED"}:
                stat["revenue"] += price_dec

    bookings_per_day = [
        {"date": day, **daily_buckets[day]}
        for day in sorted(daily_buckets.keys())
    ]

    popular_packages = sorted(
        [
            {
                "package_id": item["package_id"],
                "package_name": item["package_name"],
                "booking_count": item["booking_count"],
                "total_guests": item["total_guests"],
                "confirmed_revenue": str(pricing_service.money(item["revenue"])),
            }
            for item in package_stats.values()
        ],
        key=lambda x: (-x["booking_count"], -x["total_guests"], x["package_name"]),
    )

    return {
        "total_bookings": len(bookings),
        "counts_by_status": counts_by_status,
        "counts_by_payment_status": counts_by_payment_status,
        "counts_by_type": counts_by_type,
        "confirmed_revenue": str(pricing_service.money(confirmed_revenue)),
        "paid_revenue": str(pricing_service.money(paid_revenue)),
        "pending_pipeline_value": str(pricing_service.money(pending_pipeline)),
        "active_handoff_conversations": len(handoff_convs),
        "bookings_per_day": bookings_per_day,
        "popular_packages": popular_packages,
    }
