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

> **Incremental project:** Phases 0–4C (FastAPI foundation, database schema,
> deterministic booking engine, conversation layer, Gemini NLU endpoint
> `POST /conversations/ai-messages`, and **Phase 4C staff approval, delivery-fee
> confirmation & handoff workflow**) are implemented in code.
> Facebook Messenger, Excel, Google Calendar, SMS, and payment processing remain
> **planned for future phases**.
>
> **Phase 4C manual setup for live staff routes:** Apply
> `database/migrations/003_phase4c_staff_workflow.sql` in Supabase SQL Editor and
> set `STAFF_API_KEY` in local `.env`.

## Current status (Phases 0–4C implemented)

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

PLANNED FOR FUTURE PHASES (intentionally deferred):

* Messenger/SMS/website channels, Excel, Google Calendar, reporting, payments, multi-user RBAC.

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
| GET    | `/staff/conversations` | 200 conversations queue (`X-Staff-Key`) | 401 auth, 503 unavailable |
| POST   | `/staff/conversations/{id}/reply` | 200 staff reply stored + optional status change | 401 auth, 404/422, 503 unavailable |
| POST   | `/staff/conversations/{id}/delivery-booking` | 201 `PENDING` delivery booking from draft | 401 auth, 404/422, 503 unavailable |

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
