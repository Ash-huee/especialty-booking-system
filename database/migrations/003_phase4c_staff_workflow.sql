-- Especialty Phase 4C: Staff approval, delivery fee confirmation,
-- and review audit metadata on bookings.
--
-- How to apply: run this file once in the Supabase SQL Editor after
-- 001_initial_schema.sql and 002_phase4b_ai_and_catalog.sql.
-- It is idempotent where practical.

ALTER TABLE bookings
  ADD COLUMN IF NOT EXISTS delivery_fee NUMERIC(12, 2),
  ADD COLUMN IF NOT EXISTS staff_notes TEXT,
  ADD COLUMN IF NOT EXISTS reviewed_by TEXT,
  ADD COLUMN IF NOT EXISTS reviewed_at TIMESTAMPTZ;

ALTER TABLE bookings
  DROP CONSTRAINT IF EXISTS chk_bookings_delivery_fee;
ALTER TABLE bookings
  ADD CONSTRAINT chk_bookings_delivery_fee
  CHECK (delivery_fee IS NULL OR delivery_fee >= 0);
