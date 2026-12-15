-- Especialty Phase 4B: AI conversation draft state, food catalog,
-- booking fulfillment/event-type columns, and sample catalog prices.
--
-- How to apply: run this file once in the Supabase SQL Editor after
-- 001_initial_schema.sql. It is idempotent where practical.
--
-- Notes:
-- * bookings gains nullable event_type, fulfillment_method,
--   delivery_address, and delivery_fee_status (default NOT_APPLICABLE).
-- * menu_items stores backend-authoritative FOOD_ORDER item prices
--   (sample prices seeded below for this sample automation).
-- * conversation_drafts stores backend-enforced slot-collection state,
--   shown summary hash, confirmation status, and created_booking_id lock
--   so AI memory is never trusted for booking state or confirmation.
-- * packages is seeded with 3 sample catering packages (0 existed after
--   Phase 1-3).

-- ------------------------------------------------------------------
-- 1. Extend bookings for Phase 4B fields
-- ------------------------------------------------------------------
ALTER TABLE bookings
  ADD COLUMN IF NOT EXISTS event_type TEXT,
  ADD COLUMN IF NOT EXISTS fulfillment_method TEXT,
  ADD COLUMN IF NOT EXISTS delivery_address TEXT,
  ADD COLUMN IF NOT EXISTS delivery_fee_status TEXT NOT NULL DEFAULT 'NOT_APPLICABLE';

ALTER TABLE bookings
  DROP CONSTRAINT IF EXISTS chk_bookings_fulfillment_method;
ALTER TABLE bookings
  ADD CONSTRAINT chk_bookings_fulfillment_method
  CHECK (fulfillment_method IS NULL OR fulfillment_method IN ('PICKUP', 'DELIVERY'));

ALTER TABLE bookings
  DROP CONSTRAINT IF EXISTS chk_bookings_delivery_fee_status;
ALTER TABLE bookings
  ADD CONSTRAINT chk_bookings_delivery_fee_status
  CHECK (delivery_fee_status IN ('NOT_APPLICABLE', 'PENDING_STAFF_CONFIRMATION', 'CONFIRMED'));

-- ------------------------------------------------------------------
-- 2. menu_items (authoritative FOOD_ORDER catalog & sample prices)
-- ------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS menu_items (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  name TEXT NOT NULL UNIQUE,
  description TEXT,
  category TEXT NOT NULL DEFAULT 'food_tray'
    CONSTRAINT chk_menu_items_category
    CHECK (category IN ('food_tray', 'individual_meal', 'addon')),
  unit_price NUMERIC(12, 2) NOT NULL
    CONSTRAINT chk_menu_items_unit_price CHECK (unit_price >= 0),
  is_active BOOLEAN NOT NULL DEFAULT TRUE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_menu_items_is_active ON menu_items (is_active);

DROP TRIGGER IF EXISTS trg_menu_items_updated_at ON menu_items;
CREATE TRIGGER trg_menu_items_updated_at
  BEFORE UPDATE ON menu_items
  FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- ------------------------------------------------------------------
-- 3. conversation_drafts (backend-enforced AI slot & confirmation state)
-- ------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS conversation_drafts (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  conversation_id UUID NOT NULL UNIQUE REFERENCES conversations (id) ON DELETE RESTRICT,
  intent TEXT,
  booking_type TEXT
    CONSTRAINT chk_conversation_drafts_booking_type
    CHECK (booking_type IS NULL OR booking_type IN ('EVENT', 'FOOD_ORDER')),
  service_type TEXT
    CONSTRAINT chk_conversation_drafts_service_type
    CHECK (service_type IS NULL OR service_type IN ('catering', 'food_trays', 'party_package', 'individual_food_order')),
  draft_data JSONB NOT NULL DEFAULT '{}'::jsonb,
  confirmation_status TEXT NOT NULL DEFAULT 'NONE'
    CONSTRAINT chk_conversation_drafts_confirmation_status
    CHECK (confirmation_status IN ('NONE', 'AWAITING_CONFIRMATION', 'CONFIRMED')),
  shown_summary_hash TEXT,
  clarification_failures INTEGER NOT NULL DEFAULT 0
    CONSTRAINT chk_conversation_drafts_clarification_failures CHECK (clarification_failures >= 0),
  created_booking_id UUID REFERENCES bookings (id) ON DELETE SET NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_conversation_drafts_conversation_id
  ON conversation_drafts (conversation_id);

DROP TRIGGER IF EXISTS trg_conversation_drafts_updated_at ON conversation_drafts;
CREATE TRIGGER trg_conversation_drafts_updated_at
  BEFORE UPDATE ON conversation_drafts
  FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- ------------------------------------------------------------------
-- 4. Seed sample packages & sample menu_items (idempotent)
-- ------------------------------------------------------------------
INSERT INTO packages (name, description, price_per_person, is_active)
VALUES
  (
    'Classic Party Package',
    'Buffet setup with 3 main dishes, rice, and iced tea (sample pricing).',
    350.00,
    TRUE
  ),
  (
    'Fiesta Catering Package',
    'Full-service catering with 4 main dishes, pasta, rice, dessert, and drinks (sample pricing).',
    500.00,
    TRUE
  ),
  (
    'Grand Celebration Package',
    'Premium event catering with carving station, 5 main dishes, dessert bar, and full table styling (sample pricing).',
    750.00,
    TRUE
  )
ON CONFLICT (name) DO NOTHING;

INSERT INTO menu_items (name, description, category, unit_price, is_active)
VALUES
  (
    'Chicken Tray',
    'Party tray good for 10-12 guests (sample pricing).',
    'food_tray',
    650.00,
    TRUE
  ),
  (
    'Pasta Tray',
    'Creamy baked pasta party tray good for 10-12 guests (sample pricing).',
    'food_tray',
    550.00,
    TRUE
  ),
  (
    'Pork BBQ Tray',
    'Grilled marinated pork skewers tray, 25 sticks (sample pricing).',
    'food_tray',
    700.00,
    TRUE
  ),
  (
    'Beef Caldereta Tray',
    'Slow-braised beef caldereta party tray good for 10-12 guests (sample pricing).',
    'food_tray',
    850.00,
    TRUE
  ),
  (
    'Chicken Meal Box',
    'Individual packed meal with glazed chicken, rice, and side (sample pricing).',
    'individual_meal',
    165.00,
    TRUE
  ),
  (
    'Pork Sisig Meal',
    'Individual packed meal with sizzling pork sisig and rice (sample pricing).',
    'individual_meal',
    175.00,
    TRUE
  )
ON CONFLICT (name) DO NOTHING;
