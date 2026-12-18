"""Tests for environment-variable configuration (Phase 1).

These tests use monkeypatch so they never need real secrets.
"""

from app.core.config import Settings


def test_defaults_without_env(monkeypatch) -> None:
    """Defaults apply when no environment variables are set."""
    monkeypatch.delenv("APP_NAME", raising=False)
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("DEBUG", raising=False)
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.delenv("STAFF_API_KEY", raising=False)
    monkeypatch.delenv("FACEBOOK_VERIFY_TOKEN", raising=False)
    monkeypatch.delenv("FACEBOOK_APP_SECRET", raising=False)
    monkeypatch.delenv("FACEBOOK_PAGE_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("FACEBOOK_GRAPH_API_VERSION", raising=False)
    monkeypatch.delenv("GOOGLE_CALENDAR_ID", raising=False)
    monkeypatch.delenv("GOOGLE_SERVICE_ACCOUNT_JSON", raising=False)
    monkeypatch.delenv("BUSINESS_TIMEZONE", raising=False)
    monkeypatch.delenv("EVENT_DEFAULT_DURATION_HOURS", raising=False)
    monkeypatch.delenv("MS_GRAPH_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("MS_EXCEL_DRIVE_ID", raising=False)
    monkeypatch.delenv("MS_EXCEL_ITEM_ID", raising=False)

    settings = Settings()

    assert settings.APP_NAME == "Especialty"
    assert settings.APP_ENV == "development"
    assert settings.DEBUG is True
    assert settings.SUPABASE_URL == ""
    assert settings.SUPABASE_SERVICE_ROLE_KEY == ""
    assert settings.is_supabase_configured() is False
    assert settings.GEMINI_API_KEY == ""
    assert settings.GEMINI_MODEL == "gemini-4-hydrogen"
    assert settings.is_gemini_configured() is False
    assert settings.STAFF_API_KEY == ""
    assert settings.is_staff_configured() is False
    assert settings.is_facebook_webhook_configured() is False
    assert settings.is_facebook_send_configured() is False
    assert settings.FACEBOOK_GRAPH_API_VERSION == "v22.0"
    assert settings.is_google_calendar_configured() is False
    assert settings.is_ms_excel_configured() is False
    assert settings.BUSINESS_TIMEZONE == "Asia/Manila"
    assert settings.EVENT_DEFAULT_DURATION_HOURS == 4


def test_loads_values_from_env(monkeypatch) -> None:
    """Settings pick up values from environment variables."""
    monkeypatch.setenv("APP_NAME", "TestApp")
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DEBUG", "False")
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "dummy-key-for-test")
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-gemini-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-4-neon")
    monkeypatch.setenv("STAFF_API_KEY", "dummy-staff-key")
    monkeypatch.setenv("FACEBOOK_VERIFY_TOKEN", "fb-verify")
    monkeypatch.setenv("FACEBOOK_APP_SECRET", "fb-secret")
    monkeypatch.setenv("FACEBOOK_PAGE_ACCESS_TOKEN", "fb-page-token")
    monkeypatch.setenv("GOOGLE_CALENDAR_ID", "primary")
    monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT_JSON", '{"type":"service_account"}')
    monkeypatch.setenv("MS_GRAPH_ACCESS_TOKEN", "ms-token")
    monkeypatch.setenv("MS_EXCEL_DRIVE_ID", "drive-1")
    monkeypatch.setenv("MS_EXCEL_ITEM_ID", "item-1")

    settings = Settings()

    assert settings.APP_NAME == "TestApp"
    assert settings.APP_ENV == "test"
    assert settings.DEBUG is False
    assert settings.SUPABASE_URL == "https://example.supabase.co"
    assert settings.SUPABASE_SERVICE_ROLE_KEY == "dummy-key-for-test"
    assert settings.is_supabase_configured() is True
    assert settings.GEMINI_API_KEY == "dummy-gemini-key"
    assert settings.GEMINI_MODEL == "gemini-4-neon"
    assert settings.is_gemini_configured() is True
    assert settings.STAFF_API_KEY == "dummy-staff-key"
    assert settings.is_staff_configured() is True
    assert settings.is_facebook_webhook_configured() is True
    assert settings.is_facebook_send_configured() is True
    assert settings.is_google_calendar_configured() is True
    assert settings.is_ms_excel_configured() is True


def test_supabase_needs_both_values(monkeypatch) -> None:
    """Both URL and key are required — one alone is not enough."""
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)

    assert Settings().is_supabase_configured() is False
