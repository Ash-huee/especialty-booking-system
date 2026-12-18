"""Optional Microsoft Graph Excel Online table sync (Phase 4E).

Local `.xlsx` workbook exports work with zero cloud credentials via
`excel_service.build_bookings_workbook`. This module adds optional push
synchronization to an existing Microsoft Graph OneDrive/SharePoint Excel
table when `MS_GRAPH_ACCESS_TOKEN`, `MS_EXCEL_DRIVE_ID`, and
`MS_EXCEL_ITEM_ID` are configured.
"""

from urllib.parse import quote

import httpx

from app.core.config import settings

GRAPH_BASE = "https://graph.microsoft.com/v1.0"


class MsExcelGraphError(Exception):
    """Generic Microsoft Graph failure (never exposes bearer token)."""


class MsExcelGraphClient:
    """Thin Microsoft Graph workbook rows client."""

    def __init__(
        self,
        access_token: str | None = None,
        drive_id: str | None = None,
        item_id: str | None = None,
        table_name: str | None = None,
        timeout: float = 10.0,
    ) -> None:
        token = (
            access_token
            if access_token is not None
            else settings.MS_GRAPH_ACCESS_TOKEN
        )
        d_id = drive_id if drive_id is not None else settings.MS_EXCEL_DRIVE_ID
        i_id = item_id if item_id is not None else settings.MS_EXCEL_ITEM_ID
        t_name = table_name or settings.MS_EXCEL_TABLE_NAME or "BookingsTable"
        if not token or not d_id or not i_id:
            raise MsExcelGraphError("Microsoft Graph Excel is not configured.")
        self._token = token
        self._timeout = timeout
        self._rows_url = (
            f"{GRAPH_BASE}/drives/{quote(d_id, safe='')}"
            f"/items/{quote(i_id, safe='')}"
            f"/workbook/tables/{quote(t_name, safe='')}/rows/add"
        )

    def append_booking_rows(self, bookings: list[dict], customers: dict) -> int:
        """Append booking summary rows to the configured Excel Online table."""
        if not bookings:
            return 0
        values = []
        for b in bookings:
            cust = customers.get(b.get("customer_id"), {})
            values.append(
                [
                    str(b.get("id") or ""),
                    str(b.get("booking_type") or ""),
                    str(b.get("service_type") or ""),
                    str(b.get("event_date") or ""),
                    str(b.get("status") or ""),
                    str(b.get("payment_status") or "UNPAID"),
                    str(b.get("estimated_price") or ""),
                    str(cust.get("name") or ""),
                    str(cust.get("phone") or ""),
                    str(cust.get("email") or ""),
                ]
            )
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
        }
        try:
            resp = httpx.post(
                self._rows_url,
                headers=headers,
                json={"values": values},
                timeout=self._timeout,
            )
        except Exception as exc:
            raise MsExcelGraphError("Microsoft Graph request failed.") from exc
        if resp.status_code >= 400:
            raise MsExcelGraphError(
                f"Microsoft Graph returned HTTP {resp.status_code}."
            )
        return len(values)


def get_ms_excel_client() -> MsExcelGraphClient | None:
    """Return a configured MsExcelGraphClient, or None when unset."""
    if not settings.is_ms_excel_configured():
        return None
    return MsExcelGraphClient()
