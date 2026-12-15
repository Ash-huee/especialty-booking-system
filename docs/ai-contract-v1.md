# Phase 4A: AI Contract v1

> **Status:** Phase 4A design and contract specification (**documentation only**).
> **Not implemented yet:** Gemini integration, prompt execution, structured-output parsing, conversation draft state, Facebook Messenger, Excel, Google Calendar, and automated confirmation workflows do **not** exist in the codebase yet.
> **Source of truth:** All future Gemini AI integration (Phase 4B+) must conform to this contract.

---

## 1. Core Architectural Principle

**AI UNDERSTANDS. BACKEND DECIDES.**

* **Google Gemini** is responsible for understanding customer messages, classifying intent, extracting **explicitly stated** information, identifying ambiguities, and proposing one clear clarification question at a time.
* **Python backend** (`ConversationManager`, `BookingService`, `PricingService`, and repositories) is responsible for validating all extracted values, applying business rules, checking capacity and active packages in Supabase, calculating prices using `Decimal`, managing conversation/confirmation state, and writing to PostgreSQL.

Gemini **must never**:

* Write directly to Supabase or call repositories directly.
* Approve, confirm, or guarantee bookings or orders.
* Invent or modify prices, delivery fees, package names, dates, times, phone numbers, email addresses, quantities, addresses, or availability.
* Bypass capacity limits, required-field validation, or customer confirmation rules.
* Pretend that human staff has already reviewed or approved a request.

---

## 2. AI Architecture & Request Flow

```text
Customer Message
  ↓
Conversation Manager (Phase 3 foundation + future Phase 4B orchestration)
  ↓ (passes conversation history, current backend draft state, and latest message)
Gemini AI Layer (untrusted NLU extractor — no DB access, no rule authority)
  ↓
Structured AI Response (strict JSON adhering to Section 14)
  ↓
Python Validation & State Gate
  ├── Reject unknown/malformed fields & ignore unverified inferences
  ├── Validate email, dates, times, guest counts, items, active packages
  ├── Enforce backend confirmation state & summary snapshot lock
  ├── Check capacity (EVENT) / pricing (Decimal) via Supabase
  └── Trigger HUMAN_HANDOFF when rules or safety require staff
  ↓
Conversation Manager (stores assistant/system message & updates state)
  ↓
Customer Response
```

### Integration Boundary with Existing Code

* **Phase 3 (`app/services/conversation_manager.py`):** Currently persists the customer, opens/reuses an `active` conversation on `local_test`, and stores the incoming `customer` message. It stops there.
* **Phase 2 (`app/services/booking_service.py`):** Remains the sole deterministic gatekeeper that validates `BookingCreateRequest`, checks `business_settings.max_events_per_day`, calculates `Decimal` prices via `pricing_service.py`, and creates `PENDING` bookings.
* **Future Phase 4B+:** Will sit *between* `ConversationManager` and `BookingService`. Gemini will never invoke `BookingService` directly without Python validation, backend state tracking, and explicit customer confirmation.

---

## 3. Intent Classification

Every incoming customer turn must be classified into exactly one primary `intent`:

| Intent | Definition | Allowed Next Step |
| ------ | ---------- | ----------------- |
| `GREETING` | Customer says hello, hi, good morning, etc. without a specific request yet. | Respond naturally and introduce how Especialty can assist (event catering or food orders). |
| `BOOK_EVENT` | Customer explicitly expresses interest in booking catering or an event. | Begin or continue one-question-at-a-time event detail collection (Section 7). |
| `ORDER_FOOD` | Customer explicitly wants to order food trays or individual food orders. | Begin or continue one-question-at-a-time food order collection (Section 8). |
| `ASK_PACKAGES` | Questions about catering packages, event packages, inclusions, or package prices. | Answer using database-backed package rows only; never invent packages or prices. |
| `ASK_FOOD_ITEMS` | Questions about food items, menus, trays, meals, or food availability. | Answer using backend-verified menu/food data only (or escalate if menu catalog is not yet DB-backed). |
| `MODIFY_REQUEST` | Customer wants to modify an existing booking or order. | Clarify reference if needed and escalate to `HUMAN_HANDOFF` for staff review (automated modification is not supported). |
| `CANCEL_REQUEST` | Customer wants to cancel an existing booking or order. | Clarify reference if needed and escalate to `HUMAN_HANDOFF` for staff review (automated cancellation is not supported). |
| `GENERAL_INQUIRY` | General business questions (hours, location, policies, etc.) not covered by the specific intents above. | Answer only verified business facts, or escalate to staff if unknown. |
| `HUMAN_HANDOFF` | Customer explicitly asks to speak with a person/staff, or situation requires staff intervention. | Set `requires_human = true`, record `handoff_reason`, and transition conversation to `human_handoff`. |
| `UNKNOWN` | Intent is unclear, conflicting, or has multiple plausible interpretations. | Populate `possible_intents`, ask one clarifying question, and take **no** booking/order action. |

### Critical Safeguard: Intent ≠ Authorization

An intent classification **never** authorizes a business action by itself:

* `BOOK_EVENT` means the customer *appears* to want to book an event. It does **not** mean a booking should be created, a date is reserved, or availability is confirmed.
* `ORDER_FOOD` means the customer *appears* to want to order food. It does **not** mean an order should be placed or priced without backend validation and explicit customer confirmation.

---

## 4. Ambiguous Requests

When a customer message has multiple plausible interpretations or lacks enough context to distinguish between `EVENT` and `FOOD_ORDER` (or other intents), Gemini **must not guess**.

### Rules for Ambiguity

1. Set `intent` to `"UNKNOWN"` (or keep the current active flow only if the message is unambiguously continuing it; otherwise ask).
2. Populate `possible_intents` with the plausible intents (e.g., `["BOOK_EVENT", "ORDER_FOOD"]`).
3. Set `requires_clarification = true` and provide a single polite `clarification_question`.
4. Do **not** populate `extracted_data` with guessed fields (e.g., do not invent an event date or service type).
5. Do **not** promise availability or create any booking record.

### Required Ambiguity Examples

* **Example 1 — Ambiguous meal/catering request**
  * Customer: `"I want chicken meals for 30 people."`
  * Expected behavior: `intent = "UNKNOWN"`, `possible_intents = ["BOOK_EVENT", "ORDER_FOOD"]`. Ask whether the customer wants event catering or an individual/tray food order.
* **Example 2 — Vague planning request**
  * Customer: `"Can you arrange something nice for me next month?"`
  * Expected behavior:
    * `intent`: `"UNKNOWN"`
    * `possible_intents`: `["BOOK_EVENT", "ORDER_FOOD"]`
    * Request clarification without inventing a date, creating a booking, or promising availability.
    * Illustrative response: `"Sure! Are you planning an event with catering, or would you like to order food?"`

---

## 5. One Question at a Time

When collecting missing information, the assistant must ask **only one question at a time** unless the customer explicitly states they prefer providing multiple details at once.

### Rules

1. **Single focus:** Each clarification turn targets the next single missing field in the collection order.
2. **Retain prior answers:** The Python backend maintains accumulated slot values across turns and passes known fields into context. Gemini must extract newly stated fields and **must not** re-ask for information the customer already provided (unless a value failed backend validation and needs correction).
3. **Multi-field answers allowed:** If a customer voluntarily supplies multiple fields in one message (e.g., `"Wedding catering on December 20, 2026 at 6 PM"`), extract all explicitly provided valid fields and ask only for the *next* remaining missing field.

### Illustrative Turn-by-Turn Flow

* Customer: `"I'd like to book catering."`
* Especialty: `"Sure! What type of event are you planning?"` (or `"Sure! What date is your event?"` if event type was already specified)
* Customer: `"December 20, 2026."`
* Especialty: `"Great! What time will the event start?"`

---

## 6. Required Customer Information (Both EVENT and FOOD_ORDER)

For **both** `EVENT` bookings and `FOOD_ORDER` orders, all three customer contact fields are mandatory before booking/order submission:

1. `customer_name` — required (non-blank trimmed string).
2. `customer_phone` — required (non-blank trimmed string).
3. `customer_email` — required (non-blank trimmed string, valid email format).

### Rules

* Gemini **must never** silently invent, guess, or auto-correct an email address or phone number.
* Python **must** validate email format deterministically (e.g., `is_valid_email` or stricter validator in `app/models/customer.py`).

### Audit Note: Existing Schema & Validation Gaps (Future Implementation Requirement)

> **Do not change the database schema in Phase 4A.** The gaps below are recorded as required implementation work for Phase 4B+:

1. **`app/models/customer.py` (Phase 2/3):** Currently `normalize_customer_data()` converts blank `customer_email` to `None`, and `validate_customer()` only checks email format when `customer.email is not None`. Per the approved Phase 4A rule, initial conversation messages (`POST /conversations/messages`) may continue omitting `customer_email`, while Phase 4B+ booking/order validation must **require** a non-empty, valid `customer_email` before final `EVENT` or `FOOD_ORDER` submission.
2. **Request-model nullability (`app/models/booking.py`, `app/models/conversation.py`):** `customer_email: str = ""` is currently non-nullable at the Pydantic layer, so an explicit JSON `null` fails Pydantic shape validation rather than returning structured `{field, code, message}` errors. Updating this to `str | None = ""` should be evaluated when revising customer validation.
3. **`database/migrations/001_initial_schema.sql` (`customers` table):** `customers.email` is `TEXT` (nullable). This remains compatible with channel-first conversations (e.g., future Facebook Messenger where a customer initially only has a `facebook_id`), so keeping `customers.email` nullable in PostgreSQL while enforcing `customer_email` requirement in Python before booking/order creation avoids blocking initial chat persistence. If strict SQL-level enforcement is ever desired for all customers, a future migration (`002_...sql`) would be required and would need to account for pre-email Messenger users.

---

## 7. EVENT Booking Information & Collection Order

### Required Fields for `EVENT`

1. `customer_name`
2. `customer_phone`
3. `customer_email`
4. `event_type` (e.g., wedding, birthday, corporate event)
5. `event_date` (ISO date `YYYY-MM-DD` after backend normalization/validation)
6. `event_time` (ISO time `HH:MM` / `HH:MM:SS` after backend normalization/validation)
7. `event_location` (venue/address)
8. `guest_count` (integer `> 0`)
9. `package_id` (selected active package from the `packages` table before final submission)

### Recommended Collection Order

Collect event details **before** presenting available packages:

1. Event type
2. Event date
3. Event time
4. Event location
5. Guest count
6. Customer name
7. Customer phone
8. Customer email
9. Present available active packages retrieved from Supabase
10. Customer selects a package

### Deterministic Rules for `EVENT`

* **Packages come from DB:** The backend queries `packages` (`is_active = true`) to present real names and `price_per_person`. Gemini must never invent package names, inclusions, or prices.
* **Package validation:** Python validates that the selected `package_id` exists and is active (`PACKAGE_NOT_FOUND` / `PACKAGE_INACTIVE`).
* **Capacity check:** Python enforces `business_settings.max_events_per_day` (currently `2`), counting `EVENT` rows on `event_date` with `status != 'CANCELLED'`.
* **No premature reservation:** Collecting an `event_date` during conversation does **not** reserve or hold a slot. Capacity is checked deterministically by Python (and re-verified at final booking submission).

### Audit Note: Existing Schema & Booking Engine Gaps for `EVENT`

* **Missing `event_type` column:** `001_initial_schema.sql` has `booking_type` (`'EVENT'`, `'FOOD_ORDER'`) and `service_type` (`'catering'`, `'food_trays'`, `'party_package'`, `'individual_food_order'`), but no dedicated `event_type` column. A future `002` migration (or explicit mapping policy) is needed so `event_type` is stored cleanly without overloading `special_requests`.
* **Package currently optional in Phase 2:** `app/services/booking_service.py` currently allows `EVENT` submissions without `package_id` (leaving `estimated_price` as `null`). Phase 4A requires a selected package before final `EVENT` submission; Phase 4B+ must update `booking_service.py` validation (and add a `list_active_packages()` repository method).

---

## 8. FOOD_ORDER Information & Fulfillment Rules

### Required Fields for `FOOD_ORDER`

1. `customer_name`
2. `customer_phone`
3. `customer_email`
4. `food_items` (at least one valid item)
5. `quantity` for each food item (`> 0`)
6. `fulfillment_method` (`"PICKUP"` or `"DELIVERY"`)
   * If `fulfillment_method == "DELIVERY"`: `delivery_address` is also required.

### Optional Fields

* `special_instructions` (mapped to `special_requests`)

### Fulfillment Selection Prompt

If the customer has not chosen a fulfillment method, ask:

> `"Would you prefer to pick up your order, or have it delivered?"`

### Fulfillment Rules

* **`PICKUP`:**
  * Do **not** require a delivery address.
  * Do **not** calculate or add a delivery fee.
* **`DELIVERY`:**
  * Require a `delivery_address`.
  * Mark the delivery fee as **requiring staff confirmation**.
  * Gemini **must never** invent, estimate, or waive delivery fees.
  * Staff must determine the delivery fee and communicate it to the customer before proceeding with final order confirmation (triggers `HUMAN_HANDOFF` / staff review until fee confirmation is handled).

### Audit Note: Existing Schema & Booking Engine Gaps for `FOOD_ORDER`

* `001_initial_schema.sql` (`bookings` table) and `app/models/booking.py` (`BookingCreateRequest`) currently have **no** `fulfillment_method`, `delivery_address`, or delivery-fee confirmation fields, and `unit_price` in `booking_items` is currently supplied in `BookingCreateRequest` rather than looked up from a menu catalog table. A future migration (`002_...sql`) and catalog/validation updates will be required before implementing Phase 4B+ food-order automation.

---

## 9. Package Selection

For `EVENT` requests:

1. Collect the event and customer details first (steps 1–8 of Section 7).
2. Backend retrieves active rows from the `packages` table in Supabase (`is_active = true`).
3. Present only those real package names, descriptions, and `price_per_person` values to the customer.
4. When the customer selects a package, Python validates that the selected package exists and `is_active` is `true` before pricing (`guest_count * price_per_person` via `pricing_service.py`) and confirmation.

Gemini must never recommend imaginary packages, bundle unapproved discounts, or fabricate prices.

---

## 10. Booking Confirmation & Summary Lock

Before creating any booking or order in `bookings`, the system must display a complete summary and obtain **explicit customer confirmation**.

### Required Summary Fields

For `EVENT`:

* Event type
* Date (`event_date`)
* Time (`event_time`)
* Location (`event_location`)
* Guest count (`guest_count`)
* Selected package (name & per-person rate)
* Estimated price (calculated by `pricing_service.py`, `Decimal`)
* Customer name
* Phone number
* Email address
* Special instructions (if provided)

For `FOOD_ORDER`:

* Items and quantity per item (plus backend-verified unit prices and item subtotal)
* Fulfillment method (`PICKUP` or `DELIVERY`)
* Delivery address (if `DELIVERY`) and explicit notice that delivery fee requires staff confirmation (if `DELIVERY`)
* Estimated item total (calculated by `pricing_service.py`, `Decimal`)
* Customer name
* Phone number
* Email address
* Special instructions (if provided)

### Illustrative Confirmation Prompt

> `"Here are your booking details. Are all these details correct? Would you like me to submit your booking request?"`

### Confirmation Rules (Enforced by Backend State)

| Customer Response | Backend Action |
| ----------------- | -------------- |
| Explicit YES / confirmation | Verify summary snapshot matches current draft state → run final backend validation & capacity/package checks → create booking as `PENDING` (unless delivery fee / rule requires `HUMAN_HANDOFF`). |
| Explicit NO | Do **not** create the booking. Ask what the customer would like to change or cancel. |
| Request for changes | Invalidate any prior confirmation, return to collecting/updating the requested field(s), recalculate price if needed, and display a new summary for fresh confirmation. |
| Ambiguous response (e.g., `"maybe"`, `"looks okay I think"`, `"wait"`) | Do **not** create the booking. Ask for explicit clarification (`"Please reply yes if you'd like me to submit this booking request, or let me know what you'd like to change."`). |
| No confirmation received | Never create a booking. |

### Exact-Summary Lock & Invalidation Rule

* Confirmation applies **only** to the exact summary shown to the customer.
* If any material detail changes after confirmation (e.g., `event_date`, `event_time`, `event_location`, `guest_count`, `package_id`, `food_items`, `quantities`, `fulfillment_method`, `delivery_address`, or customer contact details), the backend **must invalidate** the previous confirmation and require a new summary and explicit confirmation.
* **Backend enforcement:** Confirmation must be tracked in backend conversation/draft state (e.g., storing a draft snapshot/checksum and confirmation state in PostgreSQL/Python), **never** solely by trusting a boolean returned by Gemini.

> **Audit Note:** `001_initial_schema.sql` does not yet have a `conversation_drafts` / `conversation_state` table or column. Adding backend draft-state persistence is required in Phase 4B+ before multi-turn AI booking collection can run safely.

---

## 11. Booking Status & Staff Approval

* **Current Phase 2 behavior (preserved):** Valid bookings created by `BookingService` always start with `status = "PENDING"` and `payment_status = "UNPAID"`. Failed/unsafe backend operations map to `HUMAN_HANDOFF`.
* **Submission ≠ Acceptance:** A customer confirming and submitting a booking request creates a `PENDING` request; it does **not** mean Especialty has accepted, confirmed, or guaranteed the event.
* **No automatic `CONFIRMED` status:** Do **not** introduce or auto-assign `CONFIRMED` (or `AWAITING_CONFIRMATION`) without a separately approved business workflow.
* **Customer messaging:** Assistant replies after submission must accurately state that the booking *request* has been submitted as pending review/confirmation, not that the event is guaranteed.

> **APPROVED BUSINESS DECISION (2026-12-16):**
> Staff approval is **mandatory** before any submitted `PENDING` booking becomes `CONFIRMED`. The AI and automated booking submission flow must never set `CONFIRMED`. Staff approval workflow implementation (and exact transition rules for `AWAITING_CONFIRMATION` vs `PENDING`) is deferred to a future phase after Phase 4A.

---

## 12. Pricing & Availability

The AI must never independently calculate, round, discount, or promise final prices or availability.

The Python backend must:

1. Validate package existence and active status against Supabase (`packages`).
2. Calculate all prices deterministically using `app/services/pricing_service.py` (`Decimal` arithmetic quantized to 2 decimal places).
3. Enforce daily event capacity using `business_settings.max_events_per_day` (counting `EVENT` rows on that date where `status != 'CANCELLED'`).
4. Reject invalid requests with structured `{field, code, message}` errors without writing partial invalid bookings.
5. Prevent duplicate or unintended booking creation (e.g., idempotency/locking between draft submission and `bookings` creation).
6. Require explicit customer confirmation of the exact shown summary before creation.
7. Require staff confirmation for `DELIVERY` fees on delivery food orders.

---

## 13. Human Handoff Policy

Any of the following situations must trigger human escalation (`requires_human = true`, non-empty `handoff_reason`, conversation status → `human_handoff`):

1. **Explicit request:** Customer asks to talk to a human, staff member, manager, or agent.
2. **Unsafe interpretation:** Gemini cannot safely interpret the request or detects contradictory/unresolvable intent.
3. **Conflicting or unusual booking details:** Requests with inconsistent dates/counts, custom venue constraints, special dietary/logistics requirements outside standard rules, or conflicting customer identity records.
4. **Delivery fee confirmation:** `FOOD_ORDER` with `fulfillment_method = "DELIVERY"` requiring staff to set and communicate the delivery fee.
5. **Outside business rules:** Requests exceeding `max_events_per_day`, requesting custom/unlisted packages, discounts, or unsupported services.
6. **Existing booking modifications or cancellations:** `MODIFY_REQUEST` or `CANCEL_REQUEST` requiring staff verification and action.
7. **Repeated clarification failures:** Repeated turns (e.g., 2–3 consecutive unclear responses) where required fields cannot be resolved cleanly.
8. **Backend/database failure:** Consistent with Phase 2/3, unexpected repository or external-service failures escalate safely without exposing internal errors.

**Strict rule:** Neither Gemini nor system templates may claim or imply that staff has already reviewed or approved a request when handing off.

---

## 14. Structured AI Response Contract (Strict JSON Schema)

Gemini must return JSON conforming strictly to the schema below. Unknown properties must be rejected (`additionalProperties: false`).

### Explicit vs. Inferred Information Rule

* **`extracted_data`** may contain **only** values **explicitly stated** by the customer in the current message (or explicitly reaffirmed by the customer).
* **`inferred_or_unverified`** captures any tentative interpretation, fuzzy date/time guess (e.g., `"next month"`, `"evening"`, `"around 30 people"`), or unverified assumption.
* **Hard rule:** Python **must never** promote values from `inferred_or_unverified` into a validated booking draft without explicit customer clarification/confirmation. If a value is uncertain, it stays out of `extracted_data` (or remains in `missing_fields`).

### JSON Schema (Draft 2020-12 / Gemini `response_json_schema` Compatible)

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "EspecialtyAIResponseV1",
  "type": "object",
  "additionalProperties": false,
  "required": [
    "intent",
    "possible_intents",
    "confidence",
    "extracted_data",
    "inferred_or_unverified",
    "missing_fields",
    "requires_clarification",
    "clarification_question",
    "customer_confirmation_signal",
    "requires_human",
    "handoff_reason"
  ],
  "properties": {
    "intent": {
      "type": "string",
      "enum": [
        "GREETING",
        "BOOK_EVENT",
        "ORDER_FOOD",
        "ASK_PACKAGES",
        "ASK_FOOD_ITEMS",
        "MODIFY_REQUEST",
        "CANCEL_REQUEST",
        "GENERAL_INQUIRY",
        "HUMAN_HANDOFF",
        "UNKNOWN"
      ]
    },
    "possible_intents": {
      "type": "array",
      "items": {
        "type": "string",
        "enum": [
          "GREETING",
          "BOOK_EVENT",
          "ORDER_FOOD",
          "ASK_PACKAGES",
          "ASK_FOOD_ITEMS",
          "MODIFY_REQUEST",
          "CANCEL_REQUEST",
          "GENERAL_INQUIRY",
          "HUMAN_HANDOFF",
          "UNKNOWN"
        ]
      }
    },
    "confidence": {
      "type": "number",
      "minimum": 0.0,
      "maximum": 1.0
    },
    "extracted_data": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "customer_name",
        "customer_phone",
        "customer_email",
        "booking_type",
        "service_type",
        "event_type",
        "event_date",
        "event_time",
        "event_location",
        "guest_count",
        "selected_package_name",
        "food_items",
        "fulfillment_method",
        "delivery_address",
        "special_instructions",
        "target_booking_reference"
      ],
      "properties": {
        "customer_name": { "type": ["string", "null"] },
        "customer_phone": { "type": ["string", "null"] },
        "customer_email": { "type": ["string", "null"] },
        "booking_type": {
          "type": ["string", "null"],
          "enum": ["EVENT", "FOOD_ORDER", null]
        },
        "service_type": {
          "type": ["string", "null"],
          "enum": [
            "catering",
            "food_trays",
            "party_package",
            "individual_food_order",
            null
          ]
        },
        "event_type": { "type": ["string", "null"] },
        "event_date": {
          "type": ["string", "null"],
          "description": "Explicitly stated calendar date in YYYY-MM-DD when unambiguous, otherwise null."
        },
        "event_time": {
          "type": ["string", "null"],
          "description": "Explicitly stated start time in HH:MM (24-hour) when unambiguous, otherwise null."
        },
        "event_location": { "type": ["string", "null"] },
        "guest_count": { "type": ["integer", "null"], "minimum": 1 },
        "selected_package_name": { "type": ["string", "null"] },
        "food_items": {
          "type": "array",
          "items": {
            "type": "object",
            "additionalProperties": false,
            "required": ["item_name", "quantity"],
            "properties": {
              "item_name": { "type": "string", "minLength": 1 },
              "quantity": { "type": ["integer", "null"], "minimum": 1 }
            }
          }
        },
        "fulfillment_method": {
          "type": ["string", "null"],
          "enum": ["PICKUP", "DELIVERY", null]
        },
        "delivery_address": { "type": ["string", "null"] },
        "special_instructions": { "type": ["string", "null"] },
        "target_booking_reference": { "type": ["string", "null"] }
      }
    },
    "inferred_or_unverified": {
      "type": "object",
      "additionalProperties": false,
      "required": ["notes", "candidate_fields"],
      "properties": {
        "notes": { "type": ["string", "null"] },
        "candidate_fields": {
          "type": "array",
          "items": {
            "type": "object",
            "additionalProperties": false,
            "required": ["field", "raw_phrase", "reason_unverified"],
            "properties": {
              "field": { "type": "string" },
              "raw_phrase": { "type": "string" },
              "reason_unverified": { "type": "string" }
            }
          }
        }
      }
    },
    "missing_fields": {
      "type": "array",
      "items": {
        "type": "string",
        "enum": [
          "booking_type",
          "service_type",
          "event_type",
          "event_date",
          "event_time",
          "event_location",
          "guest_count",
          "selected_package",
          "food_items",
          "item_quantities",
          "fulfillment_method",
          "delivery_address",
          "customer_name",
          "customer_phone",
          "customer_email",
          "explicit_confirmation"
        ]
      }
    },
    "requires_clarification": { "type": "boolean" },
    "clarification_question": { "type": ["string", "null"] },
    "customer_confirmation_signal": {
      "type": "string",
      "enum": ["NONE", "CONFIRMED", "REJECTED", "CHANGE_REQUESTED", "AMBIGUOUS"]
    },
    "requires_human": { "type": "boolean" },
    "handoff_reason": { "type": ["string", "null"] }
  }
}
```

### Schema Validation & Safety Rules (Python Layer)

1. **Confidence is not authority:** `confidence` is an uncalibrated diagnostic signal. A `confidence` of `0.99` never bypasses Python field validation, email validation, package lookup, or capacity checks.
2. **Strict parsing:** Parse with Pydantic (`extra="forbid"`). Any unknown field, wrong type, or invalid enum value causes the AI output to be rejected (triggering safe retry or `HUMAN_HANDOFF`).
3. **Missing stays missing:** Python computes authoritative `missing_fields` from its own persisted draft state; Gemini's `missing_fields` is cross-checked, never blindly trusted.
4. **No AI-supplied prices:** Notice `extracted_data` intentionally omits `unit_price`, `estimated_price`, `price_per_person`, and `delivery_fee`. Gemini cannot inject prices into the booking flow.
5. **Confirmation state lives in Python:** `customer_confirmation_signal == "CONFIRMED"` is only honored if Python's backend state confirms a complete summary was actually presented for the current unchanged draft snapshot.
6. **Logical consistency checks in Python:**
   * If `requires_human == true`, `handoff_reason` must be non-blank.
   * If `requires_clarification == true`, `clarification_question` must be non-blank.
   * If `intent == "UNKNOWN"`, `requires_clarification` or `requires_human` must be `true`.

---

## 15. Required JSON Response Examples (12 Scenarios)

All examples below use the exact schema defined in Section 14.

### 1. Greeting

Customer: `"Hi! Good morning."`

```json
{
  "intent": "GREETING",
  "possible_intents": [],
  "confidence": 0.96,
  "extracted_data": {
    "customer_name": null,
    "customer_phone": null,
    "customer_email": null,
    "booking_type": null,
    "service_type": null,
    "event_type": null,
    "event_date": null,
    "event_time": null,
    "event_location": null,
    "guest_count": null,
    "selected_package_name": null,
    "food_items": [],
    "fulfillment_method": null,
    "delivery_address": null,
    "special_instructions": null,
    "target_booking_reference": null
  },
  "inferred_or_unverified": {
    "notes": null,
    "candidate_fields": []
  },
  "missing_fields": [],
  "requires_clarification": false,
  "clarification_question": null,
  "customer_confirmation_signal": "NONE",
  "requires_human": false,
  "handoff_reason": null
}
```

### 2. Catering Price Inquiry

Customer: `"How much are your catering packages per person?"`

```json
{
  "intent": "ASK_PACKAGES",
  "possible_intents": ["BOOK_EVENT"],
  "confidence": 0.92,
  "extracted_data": {
    "customer_name": null,
    "customer_phone": null,
    "customer_email": null,
    "booking_type": null,
    "service_type": "catering",
    "event_type": null,
    "event_date": null,
    "event_time": null,
    "event_location": null,
    "guest_count": null,
    "selected_package_name": null,
    "food_items": [],
    "fulfillment_method": null,
    "delivery_address": null,
    "special_instructions": null,
    "target_booking_reference": null
  },
  "inferred_or_unverified": {
    "notes": "Customer is asking for package pricing; has not explicitly requested to book yet.",
    "candidate_fields": []
  },
  "missing_fields": [],
  "requires_clarification": false,
  "clarification_question": null,
  "customer_confirmation_signal": "NONE",
  "requires_human": false,
  "handoff_reason": null
}
```

### 3. Clear Event Booking Request

Customer: `"I want to book wedding catering for 80 guests on December 20, 2026 at 6:00 PM at Grand Oak Hall."`

```json
{
  "intent": "BOOK_EVENT",
  "possible_intents": [],
  "confidence": 0.95,
  "extracted_data": {
    "customer_name": null,
    "customer_phone": null,
    "customer_email": null,
    "booking_type": "EVENT",
    "service_type": "catering",
    "event_type": "wedding",
    "event_date": "2026-12-20",
    "event_time": "18:00",
    "event_location": "Grand Oak Hall",
    "guest_count": 80,
    "selected_package_name": null,
    "food_items": [],
    "fulfillment_method": null,
    "delivery_address": null,
    "special_instructions": null,
    "target_booking_reference": null
  },
  "inferred_or_unverified": {
    "notes": null,
    "candidate_fields": []
  },
  "missing_fields": [
    "customer_name",
    "customer_phone",
    "customer_email",
    "selected_package"
  ],
  "requires_clarification": true,
  "clarification_question": "May I have your full name for the booking request?",
  "customer_confirmation_signal": "NONE",
  "requires_human": false,
  "handoff_reason": null
}
```

### 4. Ambiguous Food Request

Customer: `"I want chicken meals for 30 people."`

```json
{
  "intent": "UNKNOWN",
  "possible_intents": ["BOOK_EVENT", "ORDER_FOOD"],
  "confidence": 0.45,
  "extracted_data": {
    "customer_name": null,
    "customer_phone": null,
    "customer_email": null,
    "booking_type": null,
    "service_type": null,
    "event_type": null,
    "event_date": null,
    "event_time": null,
    "event_location": null,
    "guest_count": null,
    "selected_package_name": null,
    "food_items": [],
    "fulfillment_method": null,
    "delivery_address": null,
    "special_instructions": null,
    "target_booking_reference": null
  },
  "inferred_or_unverified": {
    "notes": "Customer mentioned chicken meals for 30 people, which could be event catering or a food order.",
    "candidate_fields": [
      {
        "field": "guest_count",
        "raw_phrase": "30 people",
        "reason_unverified": "Unclear if this is an event guest count or 30 individual meals/tray servings."
      },
      {
        "field": "food_items",
        "raw_phrase": "chicken meals",
        "reason_unverified": "Unclear if requesting individual meals, food trays, or catering package."
      }
    ]
  },
  "missing_fields": ["booking_type"],
  "requires_clarification": true,
  "clarification_question": "Sure! Are you planning an event with catering, or would you like to place a food order?",
  "customer_confirmation_signal": "NONE",
  "requires_human": false,
  "handoff_reason": null
}
```

### 5. Food Order with Pickup

Customer: `"I'd like to order 2 Chicken Trays for pickup. Name is Ana Lopez, phone 09171234567, email ana@example.com."`

```json
{
  "intent": "ORDER_FOOD",
  "possible_intents": [],
  "confidence": 0.94,
  "extracted_data": {
    "customer_name": "Ana Lopez",
    "customer_phone": "09171234567",
    "customer_email": "ana@example.com",
    "booking_type": "FOOD_ORDER",
    "service_type": "food_trays",
    "event_type": null,
    "event_date": null,
    "event_time": null,
    "event_location": null,
    "guest_count": null,
    "selected_package_name": null,
    "food_items": [
      { "item_name": "Chicken Tray", "quantity": 2 }
    ],
    "fulfillment_method": "PICKUP",
    "delivery_address": null,
    "special_instructions": null,
    "target_booking_reference": null
  },
  "inferred_or_unverified": {
    "notes": null,
    "candidate_fields": []
  },
  "missing_fields": ["explicit_confirmation"],
  "requires_clarification": false,
  "clarification_question": null,
  "customer_confirmation_signal": "NONE",
  "requires_human": false,
  "handoff_reason": null
}
```

### 6. Food Order with Delivery

Customer: `"Please deliver 3 Pasta Trays to 45 Maple Street. I'm Marco Cruz, 09185551234, marco@example.com."`

```json
{
  "intent": "ORDER_FOOD",
  "possible_intents": [],
  "confidence": 0.93,
  "extracted_data": {
    "customer_name": "Marco Cruz",
    "customer_phone": "09185551234",
    "customer_email": "marco@example.com",
    "booking_type": "FOOD_ORDER",
    "service_type": "food_trays",
    "event_type": null,
    "event_date": null,
    "event_time": null,
    "event_location": null,
    "guest_count": null,
    "selected_package_name": null,
    "food_items": [
      { "item_name": "Pasta Tray", "quantity": 3 }
    ],
    "fulfillment_method": "DELIVERY",
    "delivery_address": "45 Maple Street",
    "special_instructions": null,
    "target_booking_reference": null
  },
  "inferred_or_unverified": {
    "notes": null,
    "candidate_fields": []
  },
  "missing_fields": [],
  "requires_clarification": false,
  "clarification_question": null,
  "customer_confirmation_signal": "NONE",
  "requires_human": true,
  "handoff_reason": "Delivery food order requires staff to determine and confirm the delivery fee before final order confirmation."
}
```

### 7. Missing Email

Context: Customer previously gave name (`"Ana Lopez"`), phone (`"09171234567"`), items, and `PICKUP`.
Customer: `"My phone is 09171234567 and my name is Ana Lopez."`

```json
{
  "intent": "ORDER_FOOD",
  "possible_intents": [],
  "confidence": 0.91,
  "extracted_data": {
    "customer_name": "Ana Lopez",
    "customer_phone": "09171234567",
    "customer_email": null,
    "booking_type": "FOOD_ORDER",
    "service_type": null,
    "event_type": null,
    "event_date": null,
    "event_time": null,
    "event_location": null,
    "guest_count": null,
    "selected_package_name": null,
    "food_items": [],
    "fulfillment_method": null,
    "delivery_address": null,
    "special_instructions": null,
    "target_booking_reference": null
  },
  "inferred_or_unverified": {
    "notes": null,
    "candidate_fields": []
  },
  "missing_fields": ["customer_email"],
  "requires_clarification": true,
  "clarification_question": "What email address should we use for your order?",
  "customer_confirmation_signal": "NONE",
  "requires_human": false,
  "handoff_reason": null
}
```

### 8. Missing Event Information

Context: Customer previously said `"I'd like to book birthday catering."`
Customer: `"December 20, 2026."`

```json
{
  "intent": "BOOK_EVENT",
  "possible_intents": [],
  "confidence": 0.92,
  "extracted_data": {
    "customer_name": null,
    "customer_phone": null,
    "customer_email": null,
    "booking_type": "EVENT",
    "service_type": "catering",
    "event_type": null,
    "event_date": "2026-12-20",
    "event_time": null,
    "event_location": null,
    "guest_count": null,
    "selected_package_name": null,
    "food_items": [],
    "fulfillment_method": null,
    "delivery_address": null,
    "special_instructions": null,
    "target_booking_reference": null
  },
  "inferred_or_unverified": {
    "notes": null,
    "candidate_fields": []
  },
  "missing_fields": [
    "event_time",
    "event_location",
    "guest_count",
    "customer_name",
    "customer_phone",
    "customer_email",
    "selected_package"
  ],
  "requires_clarification": true,
  "clarification_question": "Great! What time will the event start?",
  "customer_confirmation_signal": "NONE",
  "requires_human": false,
  "handoff_reason": null
}
```

### 9. Customer Confirmation

Context: Backend just displayed the complete event booking summary and asked `"Are all these details correct? Would you like me to submit your booking request?"`
Customer: `"Yes, all details are correct. Please submit it."`

```json
{
  "intent": "BOOK_EVENT",
  "possible_intents": [],
  "confidence": 0.97,
  "extracted_data": {
    "customer_name": null,
    "customer_phone": null,
    "customer_email": null,
    "booking_type": null,
    "service_type": null,
    "event_type": null,
    "event_date": null,
    "event_time": null,
    "event_location": null,
    "guest_count": null,
    "selected_package_name": null,
    "food_items": [],
    "fulfillment_method": null,
    "delivery_address": null,
    "special_instructions": null,
    "target_booking_reference": null
  },
  "inferred_or_unverified": {
    "notes": null,
    "candidate_fields": []
  },
  "missing_fields": [],
  "requires_clarification": false,
  "clarification_question": null,
  "customer_confirmation_signal": "CONFIRMED",
  "requires_human": false,
  "handoff_reason": null
}
```

### 10. Customer Rejection

Context: Backend displayed the complete booking summary.
Customer: `"No, don't submit it yet. That's not right."`

```json
{
  "intent": "BOOK_EVENT",
  "possible_intents": [],
  "confidence": 0.95,
  "extracted_data": {
    "customer_name": null,
    "customer_phone": null,
    "customer_email": null,
    "booking_type": null,
    "service_type": null,
    "event_type": null,
    "event_date": null,
    "event_time": null,
    "event_location": null,
    "guest_count": null,
    "selected_package_name": null,
    "food_items": [],
    "fulfillment_method": null,
    "delivery_address": null,
    "special_instructions": null,
    "target_booking_reference": null
  },
  "inferred_or_unverified": {
    "notes": null,
    "candidate_fields": []
  },
  "missing_fields": ["explicit_confirmation"],
  "requires_clarification": true,
  "clarification_question": "No problem — nothing has been submitted. Which details would you like to change, or would you prefer to cancel this request?",
  "customer_confirmation_signal": "REJECTED",
  "requires_human": false,
  "handoff_reason": null
}
```

### 11. Human Handoff

Customer: `"Can I talk to a real person about a custom corporate menu and discount?"`

```json
{
  "intent": "HUMAN_HANDOFF",
  "possible_intents": ["BOOK_EVENT"],
  "confidence": 0.96,
  "extracted_data": {
    "customer_name": null,
    "customer_phone": null,
    "customer_email": null,
    "booking_type": null,
    "service_type": null,
    "event_type": "corporate",
    "event_date": null,
    "event_time": null,
    "event_location": null,
    "guest_count": null,
    "selected_package_name": null,
    "food_items": [],
    "fulfillment_method": null,
    "delivery_address": null,
    "special_instructions": "Custom corporate menu and discount inquiry",
    "target_booking_reference": null
  },
  "inferred_or_unverified": {
    "notes": null,
    "candidate_fields": []
  },
  "missing_fields": [],
  "requires_clarification": false,
  "clarification_question": null,
  "customer_confirmation_signal": "NONE",
  "requires_human": true,
  "handoff_reason": "Customer explicitly requested a human staff member for a custom menu and discount request."
}
```

### 12. Unknown Intent

Customer: `"Can you arrange something nice for me next month?"`

```json
{
  "intent": "UNKNOWN",
  "possible_intents": ["BOOK_EVENT", "ORDER_FOOD"],
  "confidence": 0.35,
  "extracted_data": {
    "customer_name": null,
    "customer_phone": null,
    "customer_email": null,
    "booking_type": null,
    "service_type": null,
    "event_type": null,
    "event_date": null,
    "event_time": null,
    "event_location": null,
    "guest_count": null,
    "selected_package_name": null,
    "food_items": [],
    "fulfillment_method": null,
    "delivery_address": null,
    "special_instructions": null,
    "target_booking_reference": null
  },
  "inferred_or_unverified": {
    "notes": "Vague request mentioning 'next month'; cannot assume booking type or exact date.",
    "candidate_fields": [
      {
        "field": "event_date",
        "raw_phrase": "next month",
        "reason_unverified": "Relative month reference without a specific date."
      }
    ]
  },
  "missing_fields": ["booking_type"],
  "requires_clarification": true,
  "clarification_question": "Sure! Are you planning an event with catering, or would you like to order food?",
  "customer_confirmation_signal": "NONE",
  "requires_human": false,
  "handoff_reason": null
}
```

---

## 16. Summary of Future Implementation Prerequisites (Phase 4B+)

Before implementing Gemini in Phase 4B+, the following prerequisites identified during the Phase 4A audit must be addressed and approved:

1. **Mandatory email at booking submission (omit before submission allowed):** Keep `customer_email` optional during initial channel contact (`POST /conversations/messages`), while enforcing non-empty valid `customer_email` before final `EVENT` or `FOOD_ORDER` submission (and review `customer_email` nullability in Pydantic request models).
2. **Database migration (`002_...sql`):** Plan schema additions for:
   * `event_type` on `bookings` (or approved mapping to `service_type`).
   * `fulfillment_method` (`PICKUP` / `DELIVERY`), `delivery_address`, and delivery fee confirmation tracking on `bookings`.
   * Backend conversation draft/confirmation state (`conversation_drafts` or equivalent) to enforce one-question-at-a-time memory and exact-summary confirmation locking.
3. **Package requirement & sample catalog reads:** Enforce `package_id` requirement for `EVENT` bookings in `BookingService` and add a repository method to list active packages from `packages`. **Audit note:** As of 2026-12-16, the live `packages` table contains `0` rows (`active: 0`); per business approval, sample packages and sample prices will be created for this sample automation before live Phase 4B `EVENT` selection.
4. **Menu / food-item sample prices:** Create sample backend-backed food item prices (e.g., seeded `menu_items` or sample backend price catalog) for this sample automation so Python — not Gemini — supplies authoritative `unit_price`.
5. **Mandatory staff approval:** Preserve `PENDING` on automated submission; implement explicit staff approval (`PENDING` → `CONFIRMED`) only in a dedicated staff-workflow phase (staff approval is mandatory).
