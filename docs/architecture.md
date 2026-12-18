# Especialty Architecture

This document describes the intended long-term architecture and clearly
separates what is implemented in code (Phases 0–3), what is specified for
Phase 4A (`docs/ai-contract-v1.md`, design only), and what is planned for later
phases (Phase 4B+).

## Long-term conceptual flow

```text
Customer / Channel (Messenger, web, etc.)
  ↓
API / Webhook layer (FastAPI)
  ↓
Conversation Manager (buttons + natural language routing)
  ↓
Gemini AI layer (understand unstructured messages → structured data)
  ↓
Deterministic Booking Engine (validation + business rules)
  ↓
Database / Excel / Calendar / Notifications
  ↓
Reporting
```

The key principle: **AI understands, backend decides.**
Gemini helps understand what the customer meant, classify intent, and ask one
clarification question at a time; Python validates all fields, enforces prices,
capacity, and confirmation state, and writes to the database. See
`docs/ai-contract-v1.md` for the Phase 4A contract.

## Components

### 1. Channel layer — FACEBOOK MESSENGER IMPLEMENTED (Phase 4D)

Entry points where customers talk to the system:

* **Implemented (`local_test`):** `POST /conversations/messages` and `POST /conversations/ai-messages`.
* **Implemented (`facebook`, Phase 4D):** `GET /webhooks/facebook` (Meta challenge handshake) and `POST /webhooks/facebook` (`X-Hub-Signature-256` verified incoming Messenger events → Gemini AI orchestrator → outbound Graph Send API replies via `app/integrations/facebook_client.py`).
* **Planned (future):** Website chat, SMS, and other channels.

### 2. API layer — CURRENTLY IMPLEMENTED (Phase 2)

* **Implemented:** FastAPI app (`app/main.py`) with router registration.
* **Implemented:** `GET /health` router (`app/api/routes/health.py`, unchanged).
* **Implemented:** `GET /health/db` router (`app/api/routes/db_health.py`).
* **Implemented (Phase 2, verified):** `POST /bookings`
  (`app/api/routes/bookings.py`) — thin route delegating to the booking
  service (201 success / 422 validation / 409 full date / 202 handoff / 503 unconfigured).
* **Implemented (Phase 3, verified):**
  `POST /conversations/messages` + `GET /conversations/{id}`
  (`app/api/routes/conversations.py`) — thin local-test routes over the
  conversation manager (201 / 422 / 404 / 503, no AI, no channels).
* **Planned:** channel webhook endpoints (e.g. Messenger), authentication.

### 3. Conversation Manager — CURRENTLY IMPLEMENTED (Phase 3, basic flow)

* **Implemented:** `app/services/conversation_manager.py` — local-test flow
  (find/create customer → reuse/open active conversation → store customer
  message). No intent inference, no bookings, no AI (see
  `docs/conversation-layer.md`).
* **Implemented:** conversation state (`conversation_service.py`: open,
  retrieve, deterministic status transitions) and message history
  (`message_service.py`: append + oldest-first reads) on the Phase 1
  `conversations`/`messages` tables. No migration was needed.
* **Planned (future):** routing between structured buttons and
  natural-language handling, clarifying questions, Gemini interpretation.

### 4. Gemini AI layer — IMPLEMENTED IN CODE (Phase 4B; requires `002` migration + `GEMINI_API_KEY` for live use)

* **Phase 4A (`docs/ai-contract-v1.md`):** Defines the strict structured JSON
  contract, 10 intents, ambiguity/one-question-at-a-time rules, required
  customer/event/food-order fields, explicit confirmation lock, and human
  handoff triggers.
* **Implemented (Phase 4B):**
  * `app/models/ai_contract.py` — strict Pydantic schema (`extra="forbid"`)
    separating explicit `extracted_data` (no price fields) from
    `inferred_or_unverified`.
  * `app/integrations/gemini_client.py` — `google-genai` `interactions.create`
    wrapper with `response_format` JSON schema enforcement.
  * `app/services/ai_conversation_service.py` + `POST /conversations/ai-messages`
    — backend-managed slot collection, DB catalog pricing, exact-summary
    confirmation hash lock, and `BookingService(..., strict_contract=True)`
    submission (`PENDING`, mandatory staff approval before `CONFIRMED`).
* **Not implemented yet:** Live `GEMINI_API_KEY` is not configured in `.env`,
  and `database/migrations/002_phase4b_ai_and_catalog.sql` must be applied in
  Supabase SQL Editor before live AI conversation persistence.

### 5. Booking Engine (deterministic) — CURRENTLY IMPLEMENTED (Phase 2 verified)

* **Implemented:** `app/services/booking_service.py` — EVENT/FOOD_ORDER
  validation, capacity (limit from `business_settings`), Decimal pricing,
  customer matching (phone → email → create), PENDING-only creation,
  `HUMAN_HANDOFF` on unsafe states. No AI involved (see `docs/booking-engine.md`).
* **Implemented:** request models (`app/models/booking.py`,
  `app/models/customer.py`) and pricing (`app/services/pricing_service.py`).
* **Implemented:** data access (`app/integrations/booking_repository.py`)
  keeping Supabase details out of the service.
* **Verified:** `POST /bookings` manually tested against real Supabase
  (valid EVENT/FOOD_ORDER persist as PENDING; invalid requests persist
  nothing; capacity enforced) — see `docs/development-log.md`. Phase 2 complete.
* Validates structured data against business rules
  (capacity, menu, pricing, time windows).
* Creates/updates bookings, orders, party packages, food trays.
* This is plain Python logic so behavior is predictable and testable.

### 6. Database (Supabase / PostgreSQL) — CURRENTLY IMPLEMENTED (foundation verified Phase 1)

* **Implemented:** migration `database/migrations/001_initial_schema.sql`
  creating `customers`, `conversations`, `messages`, `packages`,
  `bookings`, `booking_items`, `business_settings` (see `docs/database.md`).
* **Implemented:** server-side Supabase client (`app/integrations/supabase_client.py`)
  + config (`SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`).
* **Implemented (Phase 2):** booking data-access layer
  (`app/integrations/booking_repository.py`). No schema change was needed.
* Application source of truth for customers, bookings, orders, messages.
* Supabase/PostgreSQL is the intended backend.

### 7. Microsoft Excel integration — IMPLEMENTED (Phase 4E)

* **Implemented (`GET /staff/exports/bookings.xlsx`):** `app/services/excel_service.py`
  generates a formatted 3-sheet `.xlsx` workbook (`Bookings`, `Booking Items`,
  `Summary`) using `openpyxl` directly from PostgreSQL records.
* **Implemented (optional Graph sync):** `app/integrations/ms_excel_client.py` +
  `POST /staff/exports/excel-sync` pushes rows to an Excel Online table when
  Microsoft Graph credentials are configured.
* The database remains the sole source of truth; Excel is an export/view layer.

### 8. Google Calendar integration — IMPLEMENTED (Phase 4E)

* **Implemented:** `app/integrations/google_calendar_client.py` syncs
  `CONFIRMED` `EVENT` bookings on staff approval (`POST /staff/bookings/{id}/approve`)
  and deletes events on cancellation (`POST /staff/bookings/{id}/cancel`), plus
  explicit `POST /staff/bookings/{id}/calendar-sync` (tracking
  `google_calendar_event_id` and `calendar_sync_status` via `004` migration).
* Calendar failures are recorded safely (`FAILED`) without rolling back the
  authoritative PostgreSQL booking.

### 9. Staff Approval & Human Escalation — IMPLEMENTED (Phase 4C)

* **Implemented:** `app/services/staff_service.py` + `app/api/routes/staff.py`
  (`/staff/bookings/*` and `/staff/conversations/*`, protected by `X-Staff-Key`
  matching `STAFF_API_KEY`).
* Enforces mandatory staff approval (`PENDING`/`HUMAN_HANDOFF` → `CONFIRMED`),
  terminal `CANCELLED`/`COMPLETED` transitions, `DELIVERY` fee confirmation
  (blocking approval until fee is confirmed and recomputing `estimated_price`),
  `human_handoff` queue listing/replies, and finalizing `DELIVERY` drafts into
  `PENDING` bookings.
* **Planned (future):** Automated staff push/email notifications and multi-user
  RBAC.

### 10. Reporting — IMPLEMENTED (Phase 4E)

* **Implemented:** `app/services/reporting_service.py` + `GET /staff/reports/summary`
  computes `Decimal`-safe `confirmed_revenue`, `pending_pipeline_value`,
  `counts_by_status`, `counts_by_type`, `bookings_per_day`, `popular_packages`,
  and `active_handoff_conversations` directly from PostgreSQL records.

## Summary: implemented vs. future

| Area | Current status (after Phase 4A documentation) |
| ---- | ----------------------------------------------- |
| FastAPI app + health endpoints | IMPLEMENTED (`GET /health` and `GET /health/db` verified PASS) |
| Env-based config + basic logging | IMPLEMENTED (incl. Supabase vars + `.env` loading) |
| Unit & API tests (pytest, mocked) | IMPLEMENTED (78 unit/API tests verified passing) |
| Supabase client + `GET /health/db` + migration SQL | IMPLEMENTED (`GET /health/db` and live integration tests verified PASS; `packages` table currently has 0 rows) |
| Booking engine + models + pricing | IMPLEMENTED (Phase 2 unit tests + live `test_booking_integration.py` verified PASS) |
| `POST /bookings` + repository | IMPLEMENTED (mocked API tests + live DB write/cleanup + live 422 check verified PASS) |
| Conversation layer + local-test routes | IMPLEMENTED (Phase 3 unit/API tests verified PASS; live `GET /conversations/{id}` 404 & `facebook` 422 verified; `conversations` table reachable) |
| Conversation manager | PARTIAL (basic `local_test` persistence implemented; AI/draft-state/NL routing future) |
| Phase 4A AI Contract v1 (`docs/ai-contract-v1.md`) | DOCUMENTED & APPROVED |
| Gemini AI layer & `POST /conversations/ai-messages` (Phase 4B) | IMPLEMENTED (live Gemini + Supabase verified) |
| Staff approval, delivery-fee & handoff workflow (`/staff/*`, Phase 4C) | IMPLEMENTED (unit/API tests verified; requires `003` migration + `STAFF_API_KEY` for live use) |
| Facebook Messenger (`/webhooks/facebook`, Phase 4D) | IMPLEMENTED (unit/API tests verified; requires Meta tokens in `.env` for live use) |
| Excel integration (`GET /staff/exports/bookings.xlsx`, Phase 4E) | IMPLEMENTED (`openpyxl` `.xlsx` export + optional Graph sync; unit/API verified) |
| Google Calendar integration (Phase 4E) | IMPLEMENTED (unit/API verified; requires `004` migration + service account for live sync) |
| Reporting (`GET /staff/reports/summary`, Phase 4E) | IMPLEMENTED (unit/API verified) |
| Local Web Chat (`/chat`) & Staff Dashboard (`/staff-ui`) (Phase 5) | IMPLEMENTED (FastAPI-served HTML/CSS/JS UI; unit/API verified) |
