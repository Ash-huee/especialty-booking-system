# Especialty

Especialty is a food-service / catering business automation system.

The long-term goal is to support:

* Catering / event bookings
* Food orders
* Party packages
* Food trays
* Customer conversations (buttons + natural language)
* AI-assisted understanding of customer messages
* Facebook Messenger channel
* Microsoft Excel staff booking records
* Google Calendar scheduling
* Supabase / PostgreSQL as the source of truth
* Human escalation when AI is uncertain
* Automated reporting

> **Incremental project:** Phases 0–5 (FastAPI foundation, database schema,
> deterministic booking engine, conversation layer, Gemini NLU endpoint
> `POST /conversations/ai-messages`, Phase 4C `/staff/*` workflow, Phase 4D
> `/webhooks/facebook`, Phase 4E Google Calendar/Excel/reporting, and
> **Phase 5 browser Customer Chat `/chat` & Staff Dashboard `/staff-ui`**) are
> implemented in code.
> SMS, payment processing, and multi-user RBAC remain **planned for future
> phases**.
>
> **Manual env/SQL setup for live optional features:**
> * Phase 4C `/staff/*`: `003_phase4c_staff_workflow.sql` applied; set `STAFF_API_KEY` in `.env` for live `/staff/*` HTTP auth.
> * Phase 4D `/webhooks/facebook`: set `FACEBOOK_VERIFY_TOKEN`, `FACEBOOK_APP_SECRET`, and `FACEBOOK_PAGE_ACCESS_TOKEN` in `.env`.
> * Phase 4E Calendar/Excel: `004_phase4e_calendar_sync.sql` applied (`GET /staff/exports/bookings.xlsx` and `GET /staff/reports/summary` work with no extra credentials; backend auto-sync uses `GOOGLE_CALENDAR_ID` + `GOOGLE_SERVICE_ACCOUNT_JSON`, or user-account sync via `gcalendar` plugin).

## Current status (Phases 0–4E implemented)

CURRENTLY IMPLEMENTED:

* FastAPI application (`app/main.py`)
* Health routers: `GET /health` (unchanged), `GET /health/db` (Supabase probe)
* Deterministic booking engine (no AI, verified Phase 2):
  * Request models (`app/models/booking.py`, `app/models/customer.py`)
  * Business logic (`app/services/booking_service.py`) — validation, capacity, customer matching, statuses, handoff
  * Decimal-safe pricing (`app/services/pricing_service.py`)
  * Supabase data access (`app/integrations/booking_repository.py`)
  * Thin route `POST /bookings` (`app/api/routes/bookings.py`, no rules in the route)
* Conversation + messaging foundation (no AI, verified Phase 3):
  * Request/state models (`app/models/conversation.py`, DB contract: lowercase statuses/senders/channels)
  * Services (`app/services/conversation_service.py`, `message_service.py`, `conversation_manager.py`, shared `customer_service.py`)
  * Supabase data access (`app/integrations/conversation_repository.py`)
  * Thin routes `POST /conversations/messages` + `GET /conversations/{id}` (`app/api/routes/conversations.py`)
* Environment-variable configuration incl. Supabase vars + `.env` loading
* Migration `database/migrations/001_initial_schema.sql` (unchanged, no new migration needed)
* Phase 4C staff review, approval & handoff workflow (implemented, protected by `X-Staff-Key`):
  * Staff models & deterministic workflow (`app/models/staff.py`, `app/services/staff_service.py`) — `PENDING` → `CONFIRMED` mandatory approval, `CANCELLED` / `COMPLETED` transitions, `DELIVERY` fee confirmation + recomputed total, `human_handoff` queue replies & draft finalization
  * Staff routes (`app/api/routes/staff.py`) — `/staff/bookings/*` and `/staff/conversations/*`
  * Migration `database/migrations/003_phase4c_staff_workflow.sql` (`delivery_fee`, `staff_notes`, `reviewed_by`, `reviewed_at`)

* Phase 4D Facebook Messenger webhook integration (implemented, `channel="facebook"`):
  * Signature verification (`X-Hub-Signature-256`) & Graph Send API client (`app/integrations/facebook_client.py`)
  * Webhook routes (`GET /webhooks/facebook`, `POST /webhooks/facebook` in `app/api/routes/webhooks.py`)
  * PSID customer resolution (`find_or_create_facebook_customer`) + outbound Messenger delivery for AI replies and `/staff/conversations/{id}/*` replies

* Phase 4E Google Calendar, Excel Export & Reporting (implemented, protected by `X-Staff-Key`):
  * Google Calendar service-account REST v3 client (`app/integrations/google_calendar_client.py`) — auto-syncs on staff approval/cancel + manual `POST /staff/bookings/{id}/calendar-sync`
  * Multi-sheet Excel `.xlsx` workbook export (`app/services/excel_service.py`, `GET /staff/exports/bookings.xlsx`) + optional Microsoft Graph sync (`app/integrations/ms_excel_client.py`, `POST /staff/exports/excel-sync`)
  * Decimal-safe business summary reporting (`app/services/reporting_service.py`, `GET /staff/reports/summary`)
  * Migration `database/migrations/004_phase4e_calendar_sync.sql` (`google_calendar_event_id`, `calendar_sync_status`, `calendar_synced_at`)

* Phase 5 Local Web Chat & Staff Dashboard UI (implemented, served by FastAPI):
  * Customer Chat testbed (`GET /chat`, `app/ui/chat.html`) — interactive `local_test` chat over `POST /conversations/ai-messages` + `GET /conversations/{id}` with live intent/confirmation/missing-field telemetry
  * Staff Approval & Operations Dashboard (`GET /staff-ui`, `app/ui/staff.html`) — `X-Staff-Key` login, KPI summary cards (including Paid Revenue), payment status controls (`Mark Paid` / `Mark Unpaid` synced across Supabase, Google Calendar, Reporting, and Excel), booking approve/cancel/complete/delivery-fee/calendar-sync controls, `.xlsx` download, and handoff conversation queue

PLANNED FOR FUTURE PHASES (intentionally deferred):

* SMS/website widget deployment, payments, multi-user RBAC.

## Technology stack

* Python
* FastAPI
* Uvicorn (development server)
* pytest + httpx (testing via FastAPI `TestClient`)
* python-dotenv (optional local `.env` loading)
* supabase (official Supabase Python client — Phase 1 only)

No new dependencies in Phase 2 (Pydantic arrives with FastAPI;
money uses stdlib `decimal`). No Gemini / Messenger / Excel / Calendar libraries yet.

## Current architecture (Phase 3)

```text
POST /conversations/messages → ConversationManager (orchestrates only)
  ↓ via repository
ConversationRepository → Supabase (customers/conversations/messages)

GET /conversations/{id} → metadata + oldest-first history

POST /bookings (thin route, app/api/routes/bookings.py)   [Phase 2, verified]
  ↓ BookingCreateRequest (app/models/)
BookingService (validation, capacity, Decimal pricing, PENDING/HANDOFF)
  ↓ via repository
SupabaseBookingRepository → Supabase/PostgreSQL (source of truth)

GET /health → {"status": "ok"}            (unchanged)
GET /health/db → Supabase probe           (Phase 1)
```

Future Gemini integration (Phase 4B+, specified in `docs/ai-contract-v1.md`) will
understand customer messages and output structured JSON — **Python decides**.
Full architecture: `docs/architecture.md`.
Conversation detail: `docs/conversation-layer.md`.
Phase 4A AI contract: `docs/ai-contract-v1.md`.

## Installation

1. Create and activate a virtual environment (see below).
2. Install dependencies:

```bash
pip install -r requirements.txt
```

## How to create and activate a virtual environment

Windows (PowerShell):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

macOS / Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

Deactivate at any time with:

```bash
deactivate
```

## How to run the application

From the `especialty/` directory (where `run.py` lives):

```bash
uvicorn app.main:app --reload
```

or:

```bash
python run.py
```

Then open:

* Customer Web Chat UI: <http://127.0.0.1:8000/chat> (or <http://127.0.0.1:8000/>)
* Staff Operations Dashboard: <http://127.0.0.1:8000/staff-ui>
* Health check: <http://127.0.0.1:8000/health>
* Interactive API docs: <http://127.0.0.1:8000/docs>

### Configuration

Copy the example file for local development:

Windows:

```powershell
copy .env.example .env
```

macOS / Linux:

```bash
cp .env.example .env
```

Supported variables (see `app/core/config.py`):

| Variable                  | Default       | Description                                  |
| ------------------------- | ------------- | -------------------------------------------- |
| `APP_NAME`                | `Especialty`  | Application display name                     |
| `APP_ENV`                 | `development` | Environment name                             |
| `DEBUG`                   | `True`        | `True`/`False` log level                     |
| `SUPABASE_URL`            | _(empty)_     | Supabase project URL (Phase 1, server-side)  |
| `SUPABASE_SERVICE_ROLE_KEY` | _(empty)_   | Supabase service-role key — **never commit, never expose** |
| `GEMINI_API_KEY`          | _(empty)_     | Google Gemini API key (Phase 4B, server-side — **never commit**) |
| `GEMINI_MODEL`            | `gemini-4-hydrogen` | Gemini model ID for NLU extraction (Phase 4B) |
| `STAFF_API_KEY`           | _(empty)_     | Staff API key (`X-Staff-Key` header for `/staff/*` routes, Phase 4C) |
| `FACEBOOK_VERIFY_TOKEN`   | _(empty)_     | Meta webhook verification token (`GET /webhooks/facebook`, Phase 4D) |
| `FACEBOOK_APP_SECRET`     | _(empty)_     | Meta app secret for `X-Hub-Signature-256` verification (Phase 4D) |
| `FACEBOOK_PAGE_ACCESS_TOKEN` | _(empty)_  | Meta Page access token for outbound Messenger replies (Phase 4D) |
| `FACEBOOK_GRAPH_API_VERSION` | `v22.0`    | Meta Graph API version (Phase 4D) |
| `GOOGLE_CALENDAR_ID`      | _(empty)_     | Target Google Calendar ID (Phase 4E) |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | _(empty)_ | Service account JSON path or inline JSON (Phase 4E — **never commit**) |
| `BUSINESS_TIMEZONE`       | `Asia/Manila` | Timezone for Google Calendar events (Phase 4E) |
| `EVENT_DEFAULT_DURATION_HOURS` | `4`      | Default event block length in hours (Phase 4E) |
| `MS_GRAPH_ACCESS_TOKEN`   | _(empty)_     | Optional Microsoft Graph token for Excel Online sync (Phase 4E) |

Empty Supabase values mean “not configured”: unit tests pass and
`GET /health/db` returns 503 `not_configured`.

## How to run tests

From the `especialty/` directory:

```bash
pytest
```

Normal unit tests run **without** Supabase credentials.
The live-DB test (`tests/test_db_integration.py`) is skipped automatically
unless `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` are set:

```bash
pytest tests/test_health.py tests/test_config.py tests/test_supabase_client.py tests/test_db_health.py tests/test_pricing_service.py tests/test_booking_validation.py tests/test_booking_capacity.py tests/test_booking_customer_status.py tests/test_bookings_api.py tests/test_conversation_flow.py tests/test_conversations_api.py -v
# Live checks only (need migration applied + .env configured):
pytest tests/test_db_integration.py tests/test_booking_integration.py -v
```

## Available endpoint(s)

| Method | Path         | Success response                          | Failure              |
| ------ | ------------ | ----------------------------------------- | -------------------- |
| GET    | `/health`    | `{"status": "ok"}`                        | —                    |
| GET    | `/health/db` | `{"status": "ok", "database": "connected"}` | 503 `not_configured` / `unavailable` (no credentials leaked) |
| POST   | `/bookings`  | 201 `{"status":"success","booking_id":...,"booking_status":"PENDING","estimated_price":...}` | 422 `validation_error` (structured `{field,code,message}`), 409 full date (`EVENT_CAPACITY_REACHED`), 202 `human_handoff`, 503 unconfigured DB |
| POST   | `/conversations/messages` | 201 `{"status":"success","conversation_id":...,"message_id":...,"conversation_status":"active",...}` | 422 `validation_error`, 503 unconfigured/unavailable DB |
| POST   | `/conversations/ai-messages` | 200 turn / 201 `PENDING` booking created / 202 `human_handoff` | 422 `validation_error`, 503 unconfigured DB or Gemini |
| GET    | `/conversations/{id}` | 200 conversation metadata + oldest-first messages | 404 `not_found`, 503 unavailable DB |
| GET    | `/staff/bookings` | 200 filtered booking list (`X-Staff-Key`) | 401 auth, 503 unconfigured/unavailable |
| GET    | `/staff/bookings/{id}` | 200 booking + customer + items (`X-Staff-Key`) | 401 auth, 404 not found, 503 unavailable |
| POST   | `/staff/bookings/{id}/approve` | 200 `CONFIRMED` booking (`X-Staff-Key`) | 401 auth, 404/409/422, 503 unavailable |
| POST   | `/staff/bookings/{id}/cancel` | 200 `CANCELLED` booking (`X-Staff-Key`) | 401 auth, 404/422, 503 unavailable |
| POST   | `/staff/bookings/{id}/complete` | 200 `COMPLETED` booking (`X-Staff-Key`) | 401 auth, 404/422, 503 unavailable |
| POST   | `/staff/bookings/{id}/delivery-fee` | 200 confirmed `delivery_fee` + recomputed total | 401 auth, 404/422, 503 unavailable |
| POST   | `/staff/bookings/{id}/payment-status` | 200 updated `payment_status` (`UNPAID`/`PARTIAL`/`PAID`/`PENDING`/`REFUNDED`) + Calendar re-sync | 401 auth, 404/422, 503 unavailable |
| GET    | `/staff/conversations` | 200 conversations queue (`X-Staff-Key`) | 401 auth, 503 unavailable |
| POST   | `/staff/conversations/{id}/reply` | 200 staff reply stored + optional status change | 401 auth, 404/422, 503 unavailable |
| POST   | `/staff/conversations/{id}/delivery-booking` | 201 `PENDING` delivery booking from draft | 401 auth, 404/422, 503 unavailable |
| POST   | `/staff/bookings/{id}/calendar-sync` | 200 manual Google Calendar sync (`X-Staff-Key`) | 401 auth, 404/422, 503 unconfigured/failed |
| GET    | `/staff/reports/summary` | 200 Decimal revenue/counts/popular packages (`X-Staff-Key`) | 401 auth, 422 bad dates, 503 unavailable |
| GET    | `/staff/exports/bookings.xlsx` | 200 multi-sheet `.xlsx` download (`X-Staff-Key`) | 401 auth, 422 bad dates, 503 unavailable |
| POST   | `/staff/exports/excel-sync` | 200 Microsoft Graph table row sync (`X-Staff-Key`) | 401 auth, 503 unconfigured/failed |
| GET    | `/webhooks/facebook` | 200 plain-text `hub.challenge` | 403 invalid verify token, 503 unconfigured |
| POST   | `/webhooks/facebook` | 200 `{"status":"ok","processed":...}` + Messenger reply | 400 invalid JSON, 403 invalid signature, 503 unconfigured |
| GET    | `/chat`      | 200 HTML Customer AI Chat UI (`/` redirects here) | — |
| GET    | `/staff-ui`  | 200 HTML Staff Approval & Reporting Dashboard | — |

## Database setup (manual, Phase 1)

1. Apply `database/migrations/001_initial_schema.sql` once in the Supabase SQL Editor (see `docs/database.md`).
2. Verify `SELECT * FROM business_settings;` returns `Especialty, 2`.
3. Set `SUPABASE_URL` + `SUPABASE_SERVICE_ROLE_KEY` in local `.env` (never commit).
4. `GET /health/db` should return 200 `connected`.

## Project structure

```text
especialty/
├── app/
│   ├── __init__.py
│   ├── main.py
│   ├── api/
│   │   ├── __init__.py
│   │   └── routes/
│   │       ├── __init__.py
│   │       ├── health.py
│   │       ├── db_health.py
│   │       ├── bookings.py
│   │       └── conversations.py
│   ├── core/
│   │   ├── __init__.py
│   │   └── config.py
│   ├── models/
│   │   ├── __init__.py
│   │   ├── booking.py
│   │   ├── customer.py
│   │   └── conversation.py
│   ├── services/
│   │   ├── __init__.py
│   │   ├── booking_service.py
│   │   ├── pricing_service.py
│   │   ├── customer_service.py
│   │   ├── conversation_service.py
│   │   ├── message_service.py
│   │   └── conversation_manager.py
│   └── integrations/
│       ├── __init__.py
│       ├── supabase_client.py
│       ├── booking_repository.py
│       └── conversation_repository.py
├── database/
│   └── migrations/
│       └── 001_initial_schema.sql
├── tests/
│   ├── __init__.py
│   ├── test_health.py
│   ├── test_config.py
│   ├── test_supabase_client.py
│   ├── test_db_health.py
│   ├── test_db_integration.py
│   ├── fakes.py
│   ├── test_pricing_service.py
│   ├── test_booking_validation.py
│   ├── test_booking_capacity.py
│   ├── test_booking_customer_status.py
│   ├── test_bookings_api.py
│   ├── test_booking_integration.py
│   ├── conversation_fakes.py
│   ├── test_conversation_flow.py
│   └── test_conversations_api.py
├── docs/
│   ├── ai-contract-v1.md
│   ├── architecture.md
│   ├── database.md
│   ├── booking-engine.md
│   ├── conversation-layer.md
│   └── development-log.md
├── .env.example
├── .gitignore
├── requirements.txt
├── README.md
└── run.py
```
