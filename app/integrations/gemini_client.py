"""Google Gemini API client wrapper (Phase 4B).

Uses the official `google-genai` SDK (`client.interactions.create`) with
strict structured JSON output conforming to `docs/ai-contract-v1.md`.

Security: `GEMINI_API_KEY` is server-side only and is never logged or
included in exceptions returned to callers.
"""

import json

from app.core.config import settings
from app.models.ai_contract import (
    AIContractResponse,
    get_gemini_response_json_schema,
)

try:
    from google import genai
except ImportError:  # Allows unit tests to run cleanly if SDK is absent.
    genai = None  # type: ignore


class GeminiClientError(Exception):
    """Generic Gemini extraction/validation error (never leaks credentials)."""


SYSTEM_INSTRUCTION = """You are the NLU extraction assistant for Especialty, a food-service and catering business.
Your ONLY job is to understand customer messages and return strict JSON conforming to the schema.
You NEVER approve bookings, invent prices, invent delivery fees, invent availability, or invent customer info.

Follow these strict rules:
1. Classify `intent` into one of: GREETING, BOOK_EVENT, ORDER_FOOD, ASK_PACKAGES, ASK_FOOD_ITEMS, MODIFY_REQUEST, CANCEL_REQUEST, GENERAL_INQUIRY, HUMAN_HANDOFF, UNKNOWN.
2. When a message is ambiguous (for example "chicken meals for 30 people" or "arrange something nice next month"), set `intent` to "UNKNOWN", list plausible options in `possible_intents`, set `requires_clarification=true`, and ask one clarifying question without guessing.
3. `extracted_data` must ONLY contain values EXPLICITLY stated by the customer. Never copy relative/vague guesses ("next month", "evening", "around 30") into `extracted_data`; put uncertain items in `inferred_or_unverified.candidate_fields`.
4. Never fabricate or auto-correct email addresses, phone numbers, dates (use YYYY-MM-DD only when unambiguous), times (use 24h HH:MM only when unambiguous), addresses, or package names.
5. Collect one missing field at a time unless the customer already provided multiple fields.
6. Only select package names from the provided active packages list, and food item names from the provided menu items list when matching clearly.
7. Set `requires_human=true` with a clear `handoff_reason` if the customer asks for staff, requests modifications/cancellations, asks for custom menus/discounts outside standard rules, or if delivery fee confirmation is needed.
8. Only set `customer_confirmation_signal="CONFIRMED"` if the customer explicitly confirms the previously displayed booking summary. Ambiguous replies map to "AMBIGUOUS"."""


def is_configured() -> bool:
    """Return True when GEMINI_API_KEY is configured."""
    return settings.is_gemini_configured()


def build_extraction_prompt(
    *,
    latest_message: str,
    history: list[dict],
    draft_state: dict,
    customer: dict,
    packages: list[dict],
    menu_items: list[dict],
) -> str:
    """Assemble deterministic context for Gemini NLU extraction."""
    context = {
        "known_customer": {
            "name": customer.get("name"),
            "phone": customer.get("phone"),
            "email": customer.get("email"),
        },
        "current_backend_draft": {
            "booking_type": draft_state.get("booking_type"),
            "service_type": draft_state.get("service_type"),
            "confirmation_status": draft_state.get("confirmation_status", "NONE"),
            "draft_data": draft_state.get("draft_data") or {},
        },
        "active_packages_from_db": [
            {
                "name": p.get("name"),
                "description": p.get("description"),
                "price_per_person": str(p.get("price_per_person")),
            }
            for p in packages
        ],
        "active_menu_items_from_db": [
            {
                "name": m.get("name"),
                "category": m.get("category"),
                "unit_price": str(m.get("unit_price")),
            }
            for m in menu_items
        ],
        "conversation_history_oldest_first": [
            {"sender": msg.get("sender"), "message": msg.get("message")}
            for msg in history[-15:]
        ],
        "latest_customer_message": latest_message,
    }
    return (
        "Analyze `latest_customer_message` in context of `current_backend_draft` "
        "and `conversation_history_oldest_first`. Return only valid JSON.\n\n"
        + json.dumps(context, ensure_ascii=False, indent=2)
    )


class GeminiClient:
    """Thin wrapper around google-genai Interactions API for Phase 4B."""

    def __init__(self, api_key: str | None = None, model: str | None = None) -> None:
        key = api_key if api_key is not None else settings.GEMINI_API_KEY
        if not key:
            raise GeminiClientError("Gemini API is not configured.")
        if genai is None:
            raise GeminiClientError("google-genai package is not installed.")
        try:
            self._client = genai.Client(
                api_key=key,
                http_options={
                    "timeout": 15000,
                    "retry_options": {"attempts": 1},
                },
            )
        except TypeError:
            # Allow simple test fakes that only accept api_key.
            self._client = genai.Client(api_key=key)
        self._model = model or settings.GEMINI_MODEL or "gemini-4-hydrogen"
        self._schema = get_gemini_response_json_schema()

    def analyze_message(
        self,
        *,
        latest_message: str,
        history: list[dict],
        draft_state: dict,
        customer: dict,
        packages: list[dict],
        menu_items: list[dict],
    ) -> AIContractResponse:
        """Send conversation context to Gemini and return strictly validated JSON."""
        prompt = build_extraction_prompt(
            latest_message=latest_message,
            history=history,
            draft_state=draft_state,
            customer=customer,
            packages=packages,
            menu_items=menu_items,
        )
        try:
            interaction = self._client.interactions.create(
                model=self._model,
                system_instruction=SYSTEM_INSTRUCTION,
                input=prompt,
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": self._schema,
                },
                generation_config={"thinking_level": "low"},
                store=False,
            )
            raw_text = getattr(interaction, "output_text", None)
        except Exception as exc:
            raise GeminiClientError("Gemini request failed.") from exc

        if not raw_text or not isinstance(raw_text, str):
            raise GeminiClientError("Gemini returned an empty response.")
        try:
            return AIContractResponse.model_validate_json(raw_text)
        except Exception as exc:
            raise GeminiClientError("Gemini returned invalid structured JSON.") from exc


def get_gemini_client() -> GeminiClient | None:
    """Return a configured GeminiClient, or None when GEMINI_API_KEY is unset."""
    if not is_configured():
        return None
    return GeminiClient()
