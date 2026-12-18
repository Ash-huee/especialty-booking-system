# Development Log

## Phase 0 — Backend foundation

**Date:** 2026-10-03

### Objective

Create a minimal, understandable FastAPI backend foundation that can be
tested before any business logic or external integrations are added.

### What was implemented

* Project structure under `especialty/`:
  `app/`, `app/api/routes/`, `app/core/`, `app/models/`,
  `app/services/`, `app/integrations/`, `tests/`, `docs/`.
* FastAPI application in `app/main.py` with router registration.
* Health router in `app/api/routes/health.py` exposing `GET /health`
  returning `{"status": "ok"}`.
* Environment-variable configuration in `app/core/config.py`
  (`APP_NAME`, `APP_ENV`, `DEBUG` with development defaults).
* `.env.example` with example values (no real `.env` committed).
* `requirements.txt` with only Phase 0 needs:
  `fastapi`, `uvicorn`, `pytest`, `httpx`, `python-dotenv`.
* Basic logging via `logging.basicConfig` (DEBUG/INFO based on `DEBUG`).
* Test `tests/test_health.py` verifying status 200 and body
  `{"status": "ok"}` using FastAPI `TestClient`.
* `run.py` convenience script (`uvicorn app.main:app --reload` equivalent).
* `.gitignore` for Python, venvs, `.env`, IDE, cache, OS files.
* `README.md`, `docs/architecture.md`, this log.

### What was intentionally NOT implemented

* No booking/order/party-package logic.
* No conversation manager or booking engine.
* No database models or migrations.
* No real or fake integrations for Gemini, Facebook/Messenger,
  Microsoft Excel/Graph, Supabase/PostgreSQL, or Google Calendar.
* No authentication, notifications, escalation, or reporting.

### Testing performed (Phase 0 verification — 2026-10-03)

Reported by user — all checks PASS, no code changes made:

* Virtual environment creation/activation: PASS
* Dependencies installed (`pip install -r requirements.txt`): PASS
* FastAPI server starts (`uvicorn app.main:app --reload`): PASS
* `GET /health`: PASS — HTTP status 200 OK
* `GET /openapi.json`: PASS
* `pytest`: PASS

Server log evidence:

```text
INFO: 127.0.0.1:61449 - "GET /health HTTP/1.1" 200 OK
INFO: 127.0.0.1:54328 - "GET /health HTTP/1.1" 200 OK
```

Phase 0 is accepted as tested. No Phase 1 work started.

---

## Phase 1 — Database + Supabase foundation (COMPLETED AND VERIFIED)

**Date:** 2026-10-03
**Verification date:** 2026-10-05

### Objective

Add only the database foundation and Supabase connection. No booking logic,
no AI, no channel integrations.

### What was implemented

* `database/migrations/001_initial_schema.sql`: `customers`, `conversations`,
  `messages`, `packages`, `bookings` (EVENT + FOOD_ORDER), `booking_items`,
  `business_settings` (+1 `Especialty`/2 seed row). UUIDs, FKs, TIMESTAMPTZ,
  TEXT+CHECK instead of ENUMs, NUMERIC money, non-destructive ON DELETE,
  indexes, `updated_at` triggers. See `docs/database.md`.
* `app/core/config.py`: added `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`
  (empty = not configured) + `is_supabase_configured()`.
* `app/integrations/supabase_client.py`: `is_configured()`,
  `get_supabase_client()` (None when unconfigured), `check_supabase_connection()`
  (lightweight `business_settings` query, generic errors, never leaks the key).
* `app/api/routes/db_health.py`: `GET /health/db` → 200 `connected`,
  503 `not_configured`/`unavailable`. `GET /health` untouched.
* `requirements.txt`: added `supabase` (official client). `.env.example`:
  placeholders only, no real `.env` created/modified.
* Tests: `test_config.py`, `test_supabase_client.py`, `test_db_health.py`
  (all pass without credentials, mocked); `test_db_integration.py`
  (skipped unless real credentials are set — never fakes success).
* Docs: created `docs/database.md`; updated `README.md`, `docs/architecture.md`.

### What was intentionally NOT implemented

* No repositories/CRUD, booking availability/confirmation, payments.
* No Gemini, conversation manager/chatbot, Messenger/SMS/website.
* No Excel, Calendar, AI agents, production auth.

### Testing performed

* Automated unit suite (no credentials needed): `pytest` (integration test skips automatically).
* Manual verification REQUIRED before Phase 1 is complete (not done yet):
  apply the SQL in Supabase SQL Editor, set `.env`, check
  `GET /health` → 200 `{"status": "ok"}` and
  `GET /health/db` → 200 `{"status": "ok", "database": "connected"}`.

### Final Phase 1 verification (2026-10-05, reported by user)

* Phase 1 database foundation completed.
* Supabase project created.
* Initial database migration (`database/migrations/001_initial_schema.sql`) successfully applied.
* Supabase environment configuration successfully loaded (`.env` with `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` now read via `python-dotenv` in `app/core/config.py`).
* FastAPI `GET /health` passed.
* FastAPI `GET /health/db` returned `connected`.
* Live Supabase integration test (`tests/test_db_integration.py`) passed with real credentials.
* Full pytest suite passed: **14 tests passed**.
* The test suite produced **3 deprecation warnings, but no test failures**.
* The warnings are dependency deprecation warnings (upstream packages signalling a future API change). They are not being addressed yet because they do not affect functionality — all tests pass and both health endpoints behave as specified.

Phase 1 is accepted and ready for Git commit. No Phase 2 work started.

---

## Phase 2 — Deterministic booking engine (COMPLETED AND VERIFIED)

**Date:** 2026-10-05
**Verification date:** 2026-10-06

### Objective

Implement a deterministic booking service (validation, capacity, pricing,
statuses, handoff, Supabase persistence) with no AI and no channel
integrations. The engine — not AI — decides whether a booking is valid.

### What was implemented

* `app/models/booking.py`: `BookingCreateRequest`, `BookingItemInput`
  (structure-only Pydantic), `ValidationError` (`field`/`code`/`message`).
* `app/models/customer.py`: trimming normalization, basic email check,
  shared customer rules.
* `app/services/pricing_service.py`: Decimal-only `calculate_event_price`
  (`guests × price_per_person`) and `calculate_food_order_total`
  (`sum(qty × unit_price)`), quantized to cents.
* `app/services/booking_service.py`: EVENT/FOOD_ORDER requirements,
  service-type whitelist, package active-check, capacity
  (`max_events_per_day` from DB, CANCELLED excluded, food orders exempt),
  customer matching (phone → email → create), PENDING-only creation,
  HUMAN_HANDOFF on unsafe states. No `002` migration — Phase 1 schema
  already stores everything.
* `app/integrations/booking_repository.py`: `SupabaseBookingRepository`
  (`RepositoryError` on failures) — service never touches raw Supabase.
* `app/api/routes/bookings.py`: thin `POST /bookings`
  (201 success / 422 validation / 409 full date / 202 handoff / 503
  unconfigured; unexpected exceptions become handoffs, never internals).
* Tests (mocked via `tests/fakes.py`, no credentials):
  `test_pricing_service`, `test_booking_validation`,
  `test_booking_capacity` (incl. repository query asserting
  `status != CANCELLED`), `test_booking_customer_status`,
  `test_bookings_api`; live `test_booking_integration.py` (skipped
  without credentials, FK-safe cleanup when run).
* Docs: created `docs/booking-engine.md`; updated `README.md`,
  `docs/architecture.md`.

### What was intentionally NOT implemented

* No Gemini, conversation manager/chatbot, Messenger/SMS/website.
* No Excel, Calendar, n8n, AI agents, auth, payments, confirmation flow.

### Testing performed

* New unit tests: 37 passed, plus 10 nullable-field model tests
  (`tests/test_booking_nullable.py`), all mocked (see `tests/fakes.py`).
* Manual verification performed against the real Supabase database —
  see "Final Phase 2 verification" below.

### Final Phase 2 verification (2026-10-06, reported by user, real Supabase)

* Implementation completed: EVENT + FOOD_ORDER bookings, customer matching
  (exact phone → exact email → create), deterministic validation, capacity
  via `business_settings.max_events_per_day`, Decimal pricing, Supabase
  persistence, HUMAN_HANDOFF for unsafe states, PENDING for new bookings.
* Nullable request-model correction discovered during manual testing:
  `event_location` and `special_requests` now accept null at the
  Pydantic layer (`app/models/booking.py`); business validation in
  `booking_service.py` unchanged — EVENT with null `event_location`
  remains invalid, FOOD_ORDER may carry null event fields.
* Automated tests: focused nullable-field tests 10 passed; full pytest
  suite 61 passed, 1 skipped (live-DB test without credentials in that
  shell), 3 pre-existing upstream deprecation warnings, no failures.
* Manual results, all against real Supabase:
  * A. Valid EVENT → 201, persisted, status PENDING.
  * B. Invalid EVENT (missing/null `event_location`) → 422, no booking or
    customer record created.
  * C. Capacity on 2026-10-20: first EVENT → 201, second → 201,
    third → 409 `EVENT_CAPACITY_REACHED`, third booking not created.
  * D. Valid FOOD_ORDER → 201, persisted, `estimated_price` = "600.00"
    (2 × 150 + 3 × 100).
  * E. FOOD_ORDER with no items → 422 `REQUIRED_BOOKING_ITEMS`, nothing created.
  * F. FOOD_ORDER with quantity 0 → 422 `INVALID_ITEM_QUANTITY`, nothing created.
  * G. FOOD_ORDER with negative unit_price → 422 `INVALID_ITEM_PRICE`, nothing created.
  * H. Decimal pricing verified live: 3 × 125.50 + 2 × 249.75 = 876.00
    returned and persisted correctly.
  * I–K. Customer matching verified live: reused by phone, reused by email
    with a different phone, new customer created — no duplicates.
* Major business rules verified: type-specific requirements, service-type
  whitelist, package active-check, capacity counting (CANCELLED excluded,
  food orders exempt), Decimal-only money, PENDING-only creation, handoff
  on unsafe states, validate-before-write ordering.
* Invalid requests were verified not to create database records (B, E, F, G).

Phase 2 is accepted and ready for Git commit. No Phase 3 work started.

### Known limitation (documented, not hidden)

* No multi-table transaction through the Supabase REST client: validate
  everything before writing (customer → booking → items); if item
  insertion fails after the booking row exists, the response is a handoff
  carrying the booking_id for staff reconciliation. A future phase should
  add an atomic Postgres RPC plus orphan tooling.
* Review item (intentional, minimal scope): `customer_email` remains a
  non-nullable string at the request-model layer, so an explicit JSON null
  email fails shape validation instead of reaching business validation.
  Left unchanged during the nullability correction; revisit if a channel
  legitimately sends `customer_email: null`.

---

## Phase 3 — Conversation + messaging foundation (COMPLETED AND VERIFIED)

**Date:** 2026-10-06
**Verification date:** 2026-10-06

### Objective

Build the conversation/messaging foundation that later lets Gemini and
channels talk to the deterministic booking engine — without implementing
any AI, channel, or booking-decision logic in this layer.

### What was implemented

* `app/models/conversation.py`: DB-contract constants (lowercase statuses,
  senders, channels), `ConversationMessageRequest`, result dataclasses.
* `app/services/customer_service.py`: shared phone → email → create
  resolution; `booking_service.py` refactored to use it (behavior
  unchanged, Phase 2 tests green).
* `app/services/conversation_service.py`: open/retrieve/history plus
  deterministic status transitions (`closed` terminal; unknown statuses
  and `closed` → anything rejected).
* `app/services/message_service.py`: append + oldest-first history;
  `customer`/`staff`/`system` senders (`assistant` reserved for Gemini).
* `app/services/conversation_manager.py`: 6-step local-test flow
  (validate → find/create customer → reuse/open conversation → store
  customer message → structured result). No Gemini, bookings, or intent.
* `app/integrations/conversation_repository.py`: conversation/message
  data access reusing `RepositoryError`; no new tables, no migration.
* `app/api/routes/conversations.py`: thin `POST /conversations/messages`
  (201 / 422 / 503) and `GET /conversations/{id}` (200 / 404 / 503).
* Tests (mocked via `tests/conversation_fakes.py`): 11 flow tests +
  7 API tests covering new/existing/active conversations, isolation,
  ordering, history, handoff/closed statuses, invalid input, DB failures.
* Docs: created `docs/conversation-layer.md`; updated `README.md`,
  `docs/architecture.md`.

### What was intentionally NOT implemented

* No Gemini, intent inference, Messenger/SMS/website channels
  (`local_test` only; `facebook` rejected), Excel, Calendar, n8n,
  chatbot logic, auth, payments.

### Testing performed

* New Phase 3 tests: 18 passed. Full suite: 79 passed, 1 skipped
  (live-DB test without credentials in that shell), 3 pre-existing
  upstream warnings, no failures — Phase 1 and 2 suites intact.
  The audit independently reran both suites and confirmed these results.

### Final Phase 3 verification (2026-10-06, real Supabase)

* TEST 1 — New customer / new conversation: PASS (201; customer,
  conversation, and message created and confirmed in Supabase).
* TEST 2 — Existing customer / conversation: PASS (201;
  `created_new_conversation: false`, `created_new_customer: false`;
  same IDs; second message stored under the existing conversation).
* TEST 3 — Customer isolation: PASS (201; different customer and
  conversation IDs, confirmed in Supabase).
* TEST 4 — Conversation history: PASS (200; metadata correct, two
  messages oldest-first, other customer's message excluded).
* TEST 5 — Unsupported channel (`facebook`): PASS (422
  `UNSUPPORTED_CHANNEL`; no Supabase records created).
* CLOSED CONVERSATION: not manually tested — the Phase 3 API exposes no
  status/update endpoint (deliberate; no endpoint was added just for
  testing). Covered by automated tests. Recorded here as a verification
  limitation, not a defect.
* `facebook` remains intentionally unsupported; no Gemini, Excel,
  Calendar, SMS, auth, payments, intent extraction, agents, or n8n exist.
* Conversation handling stays separate from the deterministic booking
  engine, which remains the only decider of booking validity.

Phase 3 is accepted and ready for Git checkpoint. No Phase 4 work started.

---

## Project Audit (Phases 0–3) & Phase 4A — AI Contract v1 (DOCUMENTATION ONLY)

**Date:** 2026-12-16

### Objective

Audit the existing Phase 0–3 implementation and live readiness without changing
application logic or database schema, and define the Phase 4A AI Contract v1 as
the source of truth for future Gemini integration.

### Audit findings (2026-12-16)

* **Git & repository:** On branch `master`, synchronized with `origin/master`
  at `8162ec3`, clean working tree prior to Phase 4A documentation edits.
* **Application startup & `GET /health`:** PASS — FastAPI app starts cleanly
  via Uvicorn and `TestClient`; `GET /health` returns `200 {"status": "ok"}`
  and `/openapi.json` exposes `/health`, `/health/db`, `/bookings`,
  `/conversations/messages`, and `/conversations/{conversation_id}`.
* **Automated unit & API tests (mocked repositories):** PASS — **78 passed,
  1 warning** (`StarletteDeprecationWarning` for `httpx`/`httpx2`). All Phase 1
  config/client/health tests, Phase 2 booking validation/capacity/pricing/API
  tests, and Phase 3 conversation flow/API tests pass without credentials.
* **Full `pytest -v` run (80 collected tests):** **1 failed, 78 passed,
  1 skipped, 3 warnings** in 5.39s:
  * `tests/test_db_integration.py::test_live_supabase_connection` **FAILED**
    (`RuntimeError: Supabase query failed` from `httpx.ConnectError: [Errno
    11001] getaddrinfo failed`). While `github.com` and `supabase.co` resolve
    normally, the configured `SUPABASE_URL` hostname in local `.env` fails DNS
    resolution (likely a paused, deleted, or unreachable Supabase project).
  * `tests/test_booking_integration.py::test_live_food_order_booking`
    **SKIPPED** because it evaluates `os.getenv("SUPABASE_URL")` at collection
    time before `app.core.config` runs `load_dotenv()`.
  * Same 3 pre-existing upstream deprecation warnings (`Starlette` `httpx2`,
    `supabase` `timeout` and `verify`).
* **`GET /health/db` (live Supabase check):** FAIL / BLOCKED — returns `503`
  `{"status": "error", "database": "unavailable", "detail": "Could not reach
  the database"}` due to the same DNS failure on the configured Supabase
  hostname (error handling behaves safely without leaking credentials).
* **Live Phase 2 (`POST /bookings`) & Phase 3 (`POST /conversations/messages`,
  `GET /conversations/{id}`):** Verified via mocked API tests (PASS); unable to
  verify against live Supabase while the configured Supabase host is
  unreachable.
* **Code & schema gaps identified against Phase 4A requirements:**
  1. `001_initial_schema.sql` contains no `ENABLE ROW LEVEL SECURITY` statements
     in version control (if RLS was enabled in Supabase, it was done outside
     the migration file).
  2. `customers.email` is nullable in SQL and optional in Phase 2/3 Python
     validation (`app/models/customer.py`), whereas Phase 4A requires
     `customer_email` for both `EVENT` and `FOOD_ORDER`.
  3. `customer_email: str = ""` is non-nullable at the Pydantic layer in
     `BookingCreateRequest` and `ConversationMessageRequest`.
  4. `booking_service.py` currently allows `EVENT` bookings without a
     `package_id`; Phase 4A requires package selection before final `EVENT`
     submission.
  5. `001_initial_schema.sql` and `BookingCreateRequest` lack `event_type`,
     `fulfillment_method` (`PICKUP` / `DELIVERY`), `delivery_address`,
     delivery-fee confirmation state, a menu-item price catalog, and backend
     conversation draft/confirmation state.
  6. Multi-table writes remain non-transactional via the Supabase REST client.

### What was documented in Phase 4A

* Created `docs/ai-contract-v1.md`:
  * Architecture flow (`Customer Message → Conversation Manager → Gemini →
    Structured AI Response → Python Validation → Conversation Manager →
    Customer`) enforcing **AI understands, backend decides**.
  * 10 intents (`GREETING`, `BOOK_EVENT`, `ORDER_FOOD`, `ASK_PACKAGES`,
    `ASK_FOOD_ITEMS`, `MODIFY_REQUEST`, `CANCEL_REQUEST`, `GENERAL_INQUIRY`,
    `HUMAN_HANDOFF`, `UNKNOWN`) with explicit rule that intent ≠ authorization.
  * Ambiguity handling, one-question-at-a-time rules, mandatory customer
    contact rules (`name`, `phone`, `email`), 10-step `EVENT` collection order,
    `FOOD_ORDER` `PICKUP`/`DELIVERY` fulfillment rules (staff delivery-fee
    confirmation), DB-backed package selection, exact-summary confirmation lock
    enforced by backend state, `PENDING` preservation, and human handoff triggers.
  * Strict Draft 2020-12 JSON Schema separating explicit `extracted_data` from
    `inferred_or_unverified`, plus 12 concrete JSON examples and Python-side
    safeguards.
* Updated `README.md`, `docs/architecture.md`, `docs/database.md`,
  `docs/booking-engine.md`, and `docs/development-log.md`.

### What was intentionally NOT implemented

* No Gemini SDK, API keys, prompt execution, or AI code.
* No changes to `database/migrations/001_initial_schema.sql`, booking rules,
  conversation routes, or existing tests.
* No Facebook Messenger, Google Calendar, Microsoft Excel, SMS, or payment
  integrations.

### Approved business decisions (2026-12-16)

1. **Mandatory staff approval:** Staff approval is **mandatory** before a
   submitted `PENDING` booking becomes `CONFIRMED` (automated flows must never
   auto-confirm bookings).
2. **Sample pricing catalog:** Because this is a sample automation system,
   sample backend prices (sample packages and sample food-item prices) will be
   used for Phase 4B+.
3. **Email timing:** `customer_email` may be omitted on initial conversation
   messages (`POST /conversations/messages`), and is **mandatory** before
   final booking/order submission (`EVENT` and `FOOD_ORDER`).

### Live verification update (2026-12-16, after Supabase project unpause)

After the user unpaused the Supabase project (which had been paused due to
inactivity), live database and endpoint checks were re-run without modifying
existing customer, booking, or conversation records:

* **Full `pytest -v` run:** **79 passed, 1 skipped, 3 warnings** in 4.24s
  (`tests/test_db_integration.py::test_live_supabase_connection` **PASSED**;
  `tests/test_booking_integration.py` still skipped at collection time unless
  `.env` is preloaded before collection).
* **Live booking integration test (with `.env` preloaded):**
  `tests/test_booking_integration.py::test_live_food_order_booking` **PASSED**
  (1 passed, 2 warnings in 3.77s; created and cleaned up its temporary
  `Live Test` records cleanly).
* **Health endpoints (Uvicorn):**
  * `GET /health` → `200 {"status": "ok"}` (**PASS**).
  * `GET /health/db` → `200 {"status": "ok", "database": "connected"}` (**PASS**).
* **Live Supabase schema & seed verification (read-only):** All 7 tables are
  reachable (`customers`: 8, `conversations`: 2, `messages`: 3, `packages`: 0,
  `bookings`: 8, `booking_items`: 7, `business_settings`: 1 with
  `Especialty` / `max_events_per_day = 2`).
* **Non-mutating live route checks:**
  * `POST /bookings` (invalid payload) → `422 validation_error`.
  * `POST /conversations/messages` (`channel="facebook"`) → `422 UNSUPPORTED_CHANNEL`.
  * `GET /conversations/00000000-0000-0000-0000-000000000000` → `404 not_found`.
* **Additional live finding:** The `packages` table currently has `0` rows
  (`active: 0`); real packages must be seeded in Supabase before Phase 4B
  `EVENT` package presentation/selection can be tested live.

---

## Phase 4B — Gemini NLU, Sample Catalog Migration & AI Conversation Flow

**Date:** 2026-12-16

### Objective

Implement the Phase 4A AI Contract v1 (`docs/ai-contract-v1.md`) and approved
business decisions using the official `google-genai` SDK (`gemini-4-hydrogen`),
keeping all business rules, pricing, confirmation state, and `PENDING` booking
creation deterministic in Python.

### What was implemented

* `database/migrations/002_phase4b_ai_and_catalog.sql`:
  * Extends `bookings` with `event_type`, `fulfillment_method` (`PICKUP` /
    `DELIVERY`), `delivery_address`, and `delivery_fee_status`.
  * Adds `menu_items` table with sample food-tray and individual-meal prices.
  * Adds `conversation_drafts` table for backend-owned slot collection,
    `shown_summary_hash`, `confirmation_status`, `clarification_failures`, and
    `created_booking_id` duplicate-submission lock.
  * Seeds 3 sample catering packages in `packages` and 6 sample items in
    `menu_items` (idempotent `ON CONFLICT (name) DO NOTHING`).
* `app/core/config.py`, `.env.example`, `requirements.txt`:
  * Added `google-genai>=3.8.0`, `GEMINI_API_KEY`, `GEMINI_MODEL` (default
    `gemini-4-hydrogen`), and `is_gemini_configured()`.
* `app/models/customer.py`, `app/models/booking.py`, `app/services/booking_service.py`:
  * Made `customer_email` nullable at the Pydantic layer (`str | None = ""`),
    preserved Phase 2/3 backward compatibility, and added
    `strict_contract=True` validation enforcing mandatory `customer_email`,
    `event_type` + `package_id` for `EVENT`, and `fulfillment_method` (+
    `delivery_address` for `DELIVERY`) for `FOOD_ORDER`.
* `app/integrations/booking_repository.py`, `app/integrations/conversation_repository.py`:
  * Added active `packages` and `menu_items` catalog reads, customer email
    update helper, and `conversation_drafts` read/upsert persistence.
* `app/models/ai_contract.py` & `app/integrations/gemini_client.py`:
  * Strict Pydantic contract (`extra="forbid"`, no price fields) and
    `google-genai` `client.interactions.create` wrapper enforcing JSON schema.
* `app/services/ai_conversation_service.py` & `app/api/routes/conversations.py`:
  * Added `POST /conversations/ai-messages` delegating to deterministic
    Python orchestration (one-question-at-a-time prompts, DB catalog pricing,
    capacity checks, delivery fee `human_handoff`, exact-summary hash lock,
    material-change invalidation, and `PENDING` booking submission awaiting
    mandatory staff approval).
* Tests (`tests/test_ai_contract_models.py`, `tests/test_ai_conversation_flow.py`,
  `tests/test_ai_conversations_api.py`, plus updated fakes/config tests):
  * Full `pytest -v`: **98 passed, 0 failed, 4 warnings**.

### Live Phase 4B verification (2026-12-16)

* Applied `database/migrations/002_phase4b_ai_and_catalog.sql` in Supabase and
  configured `GEMINI_API_KEY` in local `.env`.
* Verified live Supabase catalog & state tables: 3 active sample `packages`,
  6 active sample `menu_items`, and `conversation_drafts` reachable.
* Verified `GeminiClient` against live `gemini-4-hydrogen` (`v1`
  `response_format` with `type="text"`, `mime_type="application/json"`, and
  `generation_config={"thinking_level": "low"}`):
  * `"Hi, good morning!"` → `GREETING`.
  * `"I want chicken meals for 30 people."` → `UNKNOWN` with
    `possible_intents=["BOOK_EVENT", "ORDER_FOOD"]` and clarification question.
  * `"I want to book wedding catering on 2026-12-20 at 18:00 at Grand Oak Hall for 40 guests."` →
    `BOOK_EVENT` with all explicit fields extracted cleanly.
* Verified live end-to-end `POST /conversations/ai-messages` (`200`, `ASK_PACKAGES`
  returning seeded DB packages) and `GET /conversations/{id}` (`200`,
  `['customer', 'assistant']`), followed by FK-safe cleanup of test records.
* Full `pytest -v` after final edit: **98 passed, 0 failed, 4 warnings**.

---

## Phase 4C — Staff Approval, Delivery Fee Confirmation & Handoff Workflow

**Date:** 2026-12-16

### Objective

Implement the mandatory staff-approval lifecycle (`PENDING` → `CONFIRMED` /
`CANCELLED` / `COMPLETED`), `DELIVERY` fee confirmation + total recomputation,
and `human_handoff` conversation queue resolution (`/staff/*` routes protected
by `X-Staff-Key`).

### What was implemented

* `database/migrations/003_phase4c_staff_workflow.sql`:
  * Adds `delivery_fee`, `staff_notes`, `reviewed_by`, and `reviewed_at` columns
    to `bookings` with non-negative `CHECK (delivery_fee >= 0)`.
* `app/core/config.py` & `.env.example`:
  * Added `STAFF_API_KEY` and `is_staff_configured()`.
* `app/models/booking.py` & `app/services/booking_service.py`:
  * Added optional `delivery_fee` (`Decimal`) support with deterministic sum
    (`items_total + delivery_fee`) when finalizing `DELIVERY` orders.
* `app/integrations/booking_repository.py` & `app/integrations/conversation_repository.py`:
  * Added `get_booking`, `list_bookings`, `list_booking_items`, `update_booking`,
    `get_customer`, and `list_conversations`.
* `app/models/staff.py`, `app/services/staff_service.py`, `app/api/routes/staff.py`, `app/main.py`:
  * Protected `/staff/*` endpoints (`APIKeyHeader` `X-Staff-Key` with
    `hmac.compare_digest`).
  * `GET /staff/bookings`, `GET /staff/bookings/{id}`,
    `POST /staff/bookings/{id}/approve`, `POST /staff/bookings/{id}/cancel`,
    `POST /staff/bookings/{id}/complete`, `POST /staff/bookings/{id}/delivery-fee`,
    `GET /staff/conversations`, `POST /staff/conversations/{id}/reply`, and
    `POST /staff/conversations/{id}/delivery-booking`.
  * Enforces `DELIVERY_FEE_REQUIRED` before approving `DELIVERY` orders,
    event capacity guard on approval, terminal `CANCELLED`/`COMPLETED` guards,
    and duplicate-booking prevention on draft finalization.
* Tests (`tests/test_staff_workflow.py`, `tests/test_staff_api.py`, plus updated
  fakes & `test_config.py`):
  * All unit, API, and live integration tests verified passing.

### Pending manual steps for live Phase 4C usage

* Apply `database/migrations/003_phase4c_staff_workflow.sql` in the Supabase
  SQL Editor.
* Add `STAFF_API_KEY=<your-staff-secret>` to local `.env`.

---

## Phase 4D — Facebook Messenger Webhook Integration

**Date:** 2026-12-16

### Objective

Connect Facebook Messenger (`channel="facebook"`) to the Phase 4B Gemini AI
orchestrator and Phase 4C staff reply workflow with Meta webhook verification
and `X-Hub-Signature-256` request signing — without breaking `local_test`
channel boundaries and without requiring a new SQL migration (`001` already
includes `customers.facebook_id` and `conversations.channel='facebook'`).

### What was implemented

* `app/core/config.py` & `.env.example`:
  * Added `FACEBOOK_VERIFY_TOKEN`, `FACEBOOK_APP_SECRET`,
    `FACEBOOK_PAGE_ACCESS_TOKEN`, and `FACEBOOK_GRAPH_API_VERSION` (`v22.0`).
* `app/integrations/facebook_client.py`:
  * `verify_hub_signature` (timing-safe HMAC-SHA256 `X-Hub-Signature-256`).
  * `extract_messaging_events` (skips `is_echo`, `delivery`, `read`; supports
    text, postbacks, and flags attachment-only messages).
  * `FacebookMessengerClient` (`httpx.post` to Meta Graph Send API using
    `Authorization: Bearer`, splitting replies under 2000 chars, masking token
    on errors).
* `app/integrations/conversation_repository.py` & `app/services/customer_service.py`:
  * Added `find_customer_by_facebook_id`, `create_facebook_customer`,
    `update_customer_contact`, and `find_or_create_facebook_customer`.
* `app/services/ai_conversation_service.py`:
  * Extracted shared `_process_customer_turn` used by both `local_test`
    (`handle_ai_message`) and `facebook` (`handle_facebook_message`), plus
    `handle_facebook_unsupported_attachment`.
  * Persists newly collected `customer_name`, `customer_phone`, and valid
    `customer_email` onto PSID-anchored customer records.
* `app/api/routes/webhooks.py`, `app/api/routes/staff.py`, `app/main.py`:
  * Added `GET /webhooks/facebook` and `POST /webhooks/facebook`.
  * Added best-effort Messenger outbound delivery when staff replies or
    finalizes a delivery booking on a `facebook` conversation.
* Tests (`tests/test_facebook_webhook.py`, updated fakes & `test_config.py`):
  * All unit, webhook, staff, and live integration tests verified passing.

---

## Phase 4E — Google Calendar Sync, Excel Export & Business Reporting

**Date:** 2026-12-16

### Objective

Implement the remaining operational staff views derived from Supabase/PostgreSQL
as the single source of truth: Google Calendar event sync on confirmed/cancelled
events, downloadable `.xlsx` Excel workbooks (plus optional Microsoft Graph
sync), and deterministic `Decimal`-safe business summary reporting.

### What was implemented

* `database/migrations/004_phase4e_calendar_sync.sql`:
  * Adds `google_calendar_event_id`, `calendar_sync_status`
    (`NOT_SYNCED`, `SYNCED`, `FAILED`, `CANCELLED`), and `calendar_synced_at`
    to `bookings`.
* `requirements.txt`, `app/core/config.py`, `.env.example`:
  * Added `openpyxl>=3.1.0`, Google Calendar config (`GOOGLE_CALENDAR_ID`,
    `GOOGLE_SERVICE_ACCOUNT_JSON`, `BUSINESS_TIMEZONE`,
    `EVENT_DEFAULT_DURATION_HOURS`), and optional Microsoft Graph Excel config.
* `app/integrations/google_calendar_client.py`:
  * Service-account OAuth2 + Calendar v3 REST client (`create_or_update_event`,
    `cancel_event`) wired best-effort into `/staff/bookings/{id}/approve`,
    `/staff/bookings/{id}/cancel`, and manual `POST /staff/bookings/{id}/calendar-sync`.
* `app/services/reporting_service.py`:
  * Computes `total_bookings`, `counts_by_status`, `counts_by_type`,
    `confirmed_revenue`, `pending_pipeline_value`, `bookings_per_day`,
    `popular_packages`, and `active_handoff_conversations` using `Decimal`.
* `app/services/excel_service.py` & `app/integrations/ms_excel_client.py`:
  * Generates 3-sheet `.xlsx` workbooks (`Bookings`, `Booking Items`,
    `Summary`) via `GET /staff/exports/bookings.xlsx`, plus optional Graph
    `POST /staff/exports/excel-sync`.
* Tests (`tests/test_calendar_excel_reporting.py`, updated `tests/fakes.py` &
  `tests/test_config.py`):
  * All unit, API, and live integration tests verified passing.

### Live Phase 4C & 4E Calendar sync verification (2026-12-18)

* Confirmed `003_phase4c_staff_workflow.sql` and `004_phase4e_calendar_sync.sql`
  are applied in live Supabase (`delivery_fee`, `google_calendar_event_id`,
  `calendar_sync_status`, and `calendar_synced_at` columns present).
* Connected Google Calendar via `gcalendar` plugin OAuth account
  (`kent.mampusti2002@gmail.com`).
* Approved all 3 existing `PENDING` `EVENT` bookings via `staff_service.approve_booking`
  (`PENDING` → `CONFIRMED`) and synced them silently (`--send-updates none`) to
  `kent.mampusti2002@gmail.com` in `Asia/Manila` (`+08:00`), recording
  `calendar_sync_status = 'SYNCED'` and their `google_calendar_event_id`s in
  Supabase:
  * `7636830f-0bc4-4108-ae2e-c72aef19015d` (John Doe, `2026-10-10 14:00–18:00`) → `gtmh0t4b6a98uub0f8r5hsitf0`
  * `06644ccd-d187-44cf-aea0-336b70e31bd5` (Alice Santos, `2026-10-20 10:00–14:00`) → `f3fn8rkh6cc3tmgobkn5nu02f4`
  * `b8ceff7c-5618-429b-825d-25cf1d5ce8d4` (Bob Reyes, `2026-10-20 15:00–19:00`) → `nap6dr9mvvlhn36pv8hvuq1qb8`

---

## Phase 5 — Local Web Chat & Staff Approval Dashboard UI

**Date:** 2026-12-18

### Objective

Provide browser-based UIs served directly by FastAPI so customers/testers and
staff can use the AI booking chat, approval workflow, handoff queue, Excel
export, and live reporting without manually crafting JSON requests.

### What was implemented

* `app/ui/chat.html` (`GET /chat`, `GET /` redirect):
  * Interactive `local_test` Customer AI Chat calling
    `POST /conversations/ai-messages` and `GET /conversations/{id}`, with
    quick-test prompt chips and live status telemetry (intent, confirmation
    state, missing fields, estimated price, booking ID).
* `app/ui/staff.html` (`GET /staff-ui`):
  * Staff Approval & Operations Dashboard authenticating via `X-Staff-Key`
    (stored only in browser `sessionStorage`, never embedded in HTML).
  * Displays KPI cards (`GET /staff/reports/summary`), downloadable Excel
    workbook (`GET /staff/exports/bookings.xlsx`), filterable bookings table
    with Approve / Complete / Cancel / Set Delivery Fee / Sync Calendar
    controls, and conversation/handoff queue replies + delivery-draft
    finalization.
* `app/api/routes/ui.py` & `app/main.py`:
  * Registered UI routes (`GET /`, `GET /chat`, `GET /staff-ui`).
* `tests/test_ui_routes.py`:
  * Verified redirect, HTML responses, and zero secret leakage in UI HTML.

### Payment status sync (`PAID` / `UNPAID` across UI, Supabase, Calendar, Excel & Reporting)

* **Goal:** Expose staff `Mark Paid` / `Mark Unpaid` controls in `/staff-ui` that persist `bookings.payment_status` in Supabase and propagate across reporting, Excel exports/sync, and synced Google Calendar events.
* **Backend & Integrations:**
  * `app/models/staff.py`: Added `SUPPORTED_PAYMENT_STATUSES` (`UNPAID`, `PENDING`, `PARTIAL`, `PAID`, `REFUNDED`) and `StaffPaymentStatusRequest`.
  * `app/services/staff_service.py` & `app/integrations/booking_repository.py`: Added `update_payment_status` (validates reviewer and allowed statuses, blocks marking `CANCELLED` bookings as `PAID`) and `payment_status` filter support on `list_bookings`.
  * `app/api/routes/staff.py`: Added `POST /staff/bookings/{booking_id}/payment-status` (automatically re-syncing `google_calendar_event_id` if already linked in Google Calendar) and `payment_status` query filtering on `/staff/bookings`, `/staff/exports/bookings.xlsx`, and `/staff/exports/excel-sync`.
  * `app/integrations/google_calendar_client.py`: Included `Payment Status` in Calendar event descriptions.
  * `app/services/reporting_service.py`, `app/services/excel_service.py`, & `app/integrations/ms_excel_client.py`: Added `paid_revenue` and `counts_by_payment_status` to `GET /staff/reports/summary` and the Excel `Summary` sheet, plus `payment_status` column values in Graph Excel sync.
* **Dashboard UI (`app/ui/staff.html`):** Added `Paid Revenue` KPI card, `Payment` filter dropdown, `Payment` status badge column (`PAID` / `UNPAID` / `PARTIAL` / `REFUNDED`), and one-click `Mark Paid` / `Mark Unpaid` action buttons.
