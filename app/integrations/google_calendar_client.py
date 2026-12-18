"""Google Calendar scheduling integration (Phase 4E).

Google Calendar is a scheduling view derived from PostgreSQL — the booking
row in Supabase remains authoritative. Only CONFIRMED EVENT bookings (with
event_date and event_time) are synced; cancellations remove the Calendar event.

Security: service-account private keys and bearer tokens are never logged
or exposed in raised exceptions.
"""

from datetime import date, datetime, time, timedelta
import json
from pathlib import Path
from urllib.parse import quote

from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2 import service_account
import httpx

from app.core.config import settings

CALENDAR_SCOPES = ["https://www.googleapis.com/auth/calendar.events"]
CALENDAR_API_BASE = "https://www.googleapis.com/calendar/v3"


class GoogleCalendarClientError(Exception):
    """Generic Google Calendar failure (never exposes credentials)."""


def _load_service_account_info(source: str) -> dict:
    raw = (source or "").strip()
    if not raw:
        raise GoogleCalendarClientError("Google Calendar credentials are not configured.")
    if raw.startswith("{"):
        try:
            return json.loads(raw)
        except Exception as exc:
            raise GoogleCalendarClientError("Invalid Google Calendar service-account JSON.") from exc
    path = Path(raw)
    if not path.is_file():
        raise GoogleCalendarClientError("Google Calendar credentials file not found.")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise GoogleCalendarClientError("Could not read Google Calendar credentials file.") from exc


def build_calendar_event_payload(
    booking: dict,
    customer: dict | None,
    *,
    timezone_name: str = "Asia/Manila",
    duration_hours: int = 4,
) -> dict:
    """Build a Google Calendar v3 Event payload from an EVENT booking."""
    raw_date = booking.get("event_date")
    raw_time = booking.get("event_time")
    if not raw_date or not raw_time:
        raise GoogleCalendarClientError(
            "Booking must have event_date and event_time for Calendar sync."
        )
    start_dt = datetime.combine(
        date.fromisoformat(str(raw_date)),
        time.fromisoformat(str(raw_time)),
    )
    end_dt = start_dt + timedelta(hours=max(1, int(duration_hours)))

    customer_name = (customer or {}).get("name") or "Customer"
    event_label = booking.get("event_type") or booking.get("service_type") or "Event"
    summary = f"Especialty: {event_label} - {customer_name}"

    desc_lines = [
        f"Booking ID: {booking.get('id')}",
        f"Status: {booking.get('status')}",
        f"Payment Status: {booking.get('payment_status') or 'UNPAID'}",
        f"Service Type: {booking.get('service_type')}",
        f"Guest Count: {booking.get('guest_count')}",
        f"Estimated Price: {booking.get('estimated_price')}",
        f"Customer: {customer_name}",
        f"Phone: {(customer or {}).get('phone') or ''}",
        f"Email: {(customer or {}).get('email') or ''}",
    ]
    if booking.get("special_requests"):
        desc_lines.append(f"Special Requests: {booking['special_requests']}")

    payload: dict = {
        "summary": summary,
        "description": "\n".join(desc_lines),
        "start": {
            "dateTime": start_dt.strftime("%Y-%m-%dT%H:%M:%S"),
            "timeZone": timezone_name,
        },
        "end": {
            "dateTime": end_dt.strftime("%Y-%m-%dT%H:%M:%S"),
            "timeZone": timezone_name,
        },
    }
    if booking.get("event_location"):
        payload["location"] = booking["event_location"]
    return payload


class GoogleCalendarClient:
    """Google Calendar REST v3 client authenticated via Service Account."""

    def __init__(
        self,
        calendar_id: str | None = None,
        service_account_source: str | None = None,
        timezone_name: str | None = None,
        duration_hours: int | None = None,
        timeout: float = 10.0,
    ) -> None:
        self._calendar_id = (
            calendar_id if calendar_id is not None else settings.GOOGLE_CALENDAR_ID
        ).strip()
        src = (
            service_account_source
            if service_account_source is not None
            else settings.GOOGLE_SERVICE_ACCOUNT_JSON
        )
        if not self._calendar_id or not src:
            raise GoogleCalendarClientError("Google Calendar is not configured.")
        info = _load_service_account_info(src)
        try:
            self._credentials = service_account.Credentials.from_service_account_info(
                info, scopes=CALENDAR_SCOPES
            )
        except Exception as exc:
            raise GoogleCalendarClientError(
                "Invalid Google Calendar service-account credentials."
            ) from exc
        self._timezone = timezone_name or settings.BUSINESS_TIMEZONE or "Asia/Manila"
        self._duration_hours = (
            duration_hours
            if duration_hours is not None
            else settings.EVENT_DEFAULT_DURATION_HOURS
        )
        self._timeout = timeout

    def _access_token(self) -> str:
        try:
            if not self._credentials.valid or not self._credentials.token:
                self._credentials.refresh(GoogleAuthRequest())
        except Exception as exc:
            raise GoogleCalendarClientError("Google Calendar authentication failed.") from exc
        if not self._credentials.token:
            raise GoogleCalendarClientError("Google Calendar authentication failed.")
        return self._credentials.token

    def create_or_update_event(self, booking: dict, customer: dict | None) -> str:
        """Create or update a Calendar event for a CONFIRMED booking; return event_id."""
        payload = build_calendar_event_payload(
            booking,
            customer,
            timezone_name=self._timezone,
            duration_hours=self._duration_hours,
        )
        headers = {
            "Authorization": f"Bearer {self._access_token()}",
            "Content-Type": "application/json",
        }
        cal_enc = quote(self._calendar_id, safe="")
        existing_id = (booking.get("google_calendar_event_id") or "").strip()
        if existing_id:
            url = f"{CALENDAR_API_BASE}/calendars/{cal_enc}/events/{quote(existing_id, safe='')}"
            method = httpx.patch
        else:
            url = f"{CALENDAR_API_BASE}/calendars/{cal_enc}/events"
            method = httpx.post
        try:
            resp = method(url, headers=headers, json=payload, timeout=self._timeout)
        except Exception as exc:
            raise GoogleCalendarClientError("Google Calendar API request failed.") from exc
        if resp.status_code >= 400:
            raise GoogleCalendarClientError(
                f"Google Calendar API returned HTTP {resp.status_code}."
            )
        data = resp.json()
        event_id = data.get("id") or existing_id
        if not event_id:
            raise GoogleCalendarClientError("Google Calendar returned no event id.")
        return event_id

    def cancel_event(self, event_id: str) -> None:
        """Delete a Calendar event when a booking is cancelled."""
        clean_id = (event_id or "").strip()
        if not clean_id:
            return
        headers = {"Authorization": f"Bearer {self._access_token()}"}
        cal_enc = quote(self._calendar_id, safe="")
        url = f"{CALENDAR_API_BASE}/calendars/{cal_enc}/events/{quote(clean_id, safe='')}"
        try:
            resp = httpx.delete(url, headers=headers, timeout=self._timeout)
        except Exception as exc:
            raise GoogleCalendarClientError("Google Calendar delete request failed.") from exc
        if resp.status_code in (404, 410):
            return
        if resp.status_code >= 400:
            raise GoogleCalendarClientError(
                f"Google Calendar API returned HTTP {resp.status_code}."
            )


def get_calendar_client() -> GoogleCalendarClient | None:
    """Return a configured GoogleCalendarClient, or None when unset."""
    if not settings.is_google_calendar_configured():
        return None
    return GoogleCalendarClient()
