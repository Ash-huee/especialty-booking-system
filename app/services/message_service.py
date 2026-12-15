"""Message service (Phase 3).

Appends messages and reads history in chronological order. Message rows
are append-only (the table has no updated_at) — this service never edits
or deletes. No Gemini, no booking decisions.
"""

from app.models.booking import ValidationError
from app.models.conversation import (
    SENDER_ASSISTANT,
    SENDER_CUSTOMER,
    SUPPORTED_SENDERS,
)


def validate_message_text(text: str) -> list[ValidationError]:
    """A message must contain non-blank content."""
    if (text or "").strip():
        return []
    return [
        ValidationError(
            field="message",
            code="REQUIRED_MESSAGE",
            message="Message content is required.",
        )
    ]


def store_message(
    conversation_id: str, sender: str, text: str, repository
) -> dict:
    """Append one message row. Raises RepositoryError on database failure."""
    if sender not in SUPPORTED_SENDERS:
        raise ValueError(
            f"Unsupported sender: {sender!r}. "
            "Sender must be one of: customer, assistant, staff, system."
        )
    return repository.create_message(conversation_id, sender, text.strip())


def store_customer_message(
    conversation_id: str, text: str, repository
) -> dict:
    """Append an incoming customer message."""
    return store_message(conversation_id, SENDER_CUSTOMER, text, repository)


def store_assistant_message(
    conversation_id: str, text: str, repository
) -> dict:
    """Append an assistant reply message (Phase 4B)."""
    return store_message(conversation_id, SENDER_ASSISTANT, text, repository)


def get_history(conversation_id: str, repository) -> list[dict]:
    """Return a conversation's messages, oldest first."""
    return repository.list_messages(conversation_id)
