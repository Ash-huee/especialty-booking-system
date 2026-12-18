"""Application configuration using environment variables.

This module is intentionally simple so it is easy to understand
for a junior backend developer:

* Values come from environment variables.
* Sensible development defaults are provided.
* No secrets are stored in source code.
* A real `.env` file is never committed (see `.env.example`).
"""

import os
from pathlib import Path

from dotenv import load_dotenv

# Load the project's root `.env` file (especialty/.env) before any
# os.getenv() calls below. override=False (the default) keeps actual
# environment variables taking precedence over .env values.
load_dotenv(Path(__file__).resolve().parents[2] / ".env")


def _get_bool(name: str, default: bool) -> bool:
    """Read a boolean environment variable.

    Accepts: "true", "1", "yes" (case-insensitive) as True.
    """
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in ("true", "1", "yes")


def _get_int(name: str, default: int) -> int:
    """Read a positive integer environment variable with fallback."""
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    try:
        parsed = int(value.strip())
        return parsed if parsed > 0 else default
    except ValueError:
        return default


class Settings:
    """Simple container for application settings."""

    def __init__(self) -> None:
        self.APP_NAME: str = os.getenv("APP_NAME", "Especialty")
        self.APP_ENV: str = os.getenv("APP_ENV", "development")
        self.DEBUG: bool = _get_bool("DEBUG", True)
        # Supabase connection (Phase 1). Server-side only — never log
        # or expose SUPABASE_SERVICE_ROLE_KEY. Empty string means
        # "not configured" so local unit tests run without credentials.
        self.SUPABASE_URL: str = os.getenv("SUPABASE_URL", "")
        self.SUPABASE_SERVICE_ROLE_KEY: str = os.getenv(
            "SUPABASE_SERVICE_ROLE_KEY", ""
        )
        # Google Gemini API (Phase 4B). Server-side only — never log
        # or expose GEMINI_API_KEY. Empty string means "not configured".
        self.GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "")
        self.GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-4-hydrogen")
        # Staff Workflow API key (Phase 4C). Server-side only — never log
        # or expose STAFF_API_KEY. Empty string means "not configured".
        self.STAFF_API_KEY: str = os.getenv("STAFF_API_KEY", "")
        # Facebook Messenger (Phase 4D). Server-side only — never log
        # or expose tokens/secrets. Empty string means "not configured".
        self.FACEBOOK_VERIFY_TOKEN: str = os.getenv("FACEBOOK_VERIFY_TOKEN", "")
        self.FACEBOOK_APP_SECRET: str = os.getenv("FACEBOOK_APP_SECRET", "")
        self.FACEBOOK_PAGE_ACCESS_TOKEN: str = os.getenv(
            "FACEBOOK_PAGE_ACCESS_TOKEN", ""
        )
        self.FACEBOOK_GRAPH_API_VERSION: str = os.getenv(
            "FACEBOOK_GRAPH_API_VERSION", "v22.0"
        )
        # Google Calendar (Phase 4E). Server-side only — never log credentials.
        self.GOOGLE_CALENDAR_ID: str = os.getenv("GOOGLE_CALENDAR_ID", "")
        self.GOOGLE_SERVICE_ACCOUNT_JSON: str = os.getenv(
            "GOOGLE_SERVICE_ACCOUNT_JSON", ""
        )
        self.BUSINESS_TIMEZONE: str = os.getenv("BUSINESS_TIMEZONE", "Asia/Manila")
        self.EVENT_DEFAULT_DURATION_HOURS: int = _get_int(
            "EVENT_DEFAULT_DURATION_HOURS", 4
        )
        # Optional Microsoft Graph Excel Online (Phase 4E).
        self.MS_GRAPH_ACCESS_TOKEN: str = os.getenv("MS_GRAPH_ACCESS_TOKEN", "")
        self.MS_EXCEL_DRIVE_ID: str = os.getenv("MS_EXCEL_DRIVE_ID", "")
        self.MS_EXCEL_ITEM_ID: str = os.getenv("MS_EXCEL_ITEM_ID", "")
        self.MS_EXCEL_TABLE_NAME: str = os.getenv(
            "MS_EXCEL_TABLE_NAME", "BookingsTable"
        )

    def is_supabase_configured(self) -> bool:
        """Return True only when both Supabase variables are set."""
        return bool(self.SUPABASE_URL and self.SUPABASE_SERVICE_ROLE_KEY)

    def is_gemini_configured(self) -> bool:
        """Return True when GEMINI_API_KEY is set."""
        return bool(self.GEMINI_API_KEY)

    def is_staff_configured(self) -> bool:
        """Return True when STAFF_API_KEY is set."""
        return bool(self.STAFF_API_KEY)

    def is_facebook_webhook_configured(self) -> bool:
        """Return True when verify token and app secret are set."""
        return bool(self.FACEBOOK_VERIFY_TOKEN and self.FACEBOOK_APP_SECRET)

    def is_facebook_send_configured(self) -> bool:
        """Return True when Page access token is set."""
        return bool(self.FACEBOOK_PAGE_ACCESS_TOKEN)

    def is_google_calendar_configured(self) -> bool:
        """Return True when Calendar ID and service-account JSON/path are set."""
        return bool(self.GOOGLE_CALENDAR_ID and self.GOOGLE_SERVICE_ACCOUNT_JSON)

    def is_ms_excel_configured(self) -> bool:
        """Return True when Microsoft Graph Excel Online variables are set."""
        return bool(
            self.MS_GRAPH_ACCESS_TOKEN
            and self.MS_EXCEL_DRIVE_ID
            and self.MS_EXCEL_ITEM_ID
        )


settings = Settings()
