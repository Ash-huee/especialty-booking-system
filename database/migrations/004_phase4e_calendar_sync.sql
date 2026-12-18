-- Especialty Phase 4E: Google Calendar sync metadata on bookings.
--
-- How to apply: run this file once in the Supabase SQL Editor after
-- 001_initial_schema.sql, 002_phase4b_ai_and_catalog.sql, and
-- 003_phase4c_staff_workflow.sql. It is idempotent where practical.

ALTER TABLE bookings
  ADD COLUMN IF NOT EXISTS google_calendar_event_id TEXT,
  ADD COLUMN IF NOT EXISTS calendar_sync_status TEXT NOT NULL DEFAULT 'NOT_SYNCED',
  ADD COLUMN IF NOT EXISTS calendar_synced_at TIMESTAMPTZ;

ALTER TABLE bookings
  DROP CONSTRAINT IF EXISTS chk_bookings_calendar_sync_status;
ALTER TABLE bookings
  ADD CONSTRAINT chk_bookings_calendar_sync_status
  CHECK (calendar_sync_status IN ('NOT_SYNCED', 'SYNCED', 'FAILED', 'CANCELLED'));
