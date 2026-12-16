"""Supabase data-access layer for conversations and messages (Phase 3).

Follows the Phase 2 repository pattern: the services talk to THIS class,
never to raw Supabase calls, and unexpected database problems raise
RepositoryError (reused from `booking_repository`, not duplicated) with a
generic message so callers never leak internals.

Uses the Phase 1 tables as-is — no migration, no new tables.
"""

from app.integrations.booking_repository import RepositoryError


class ConversationRepository:
    """Thin wrapper around a Supabase client for conversation operations."""

    def __init__(self, client) -> None:
        self.client = client

    # -- customers (same customers table as the booking engine) --------------

    def find_customer_by_phone(self, phone: str) -> dict | None:
        """Return the first customer with this exact phone, or None."""
        try:
            response = (
                self.client.table("customers")
                .select("*")
                .eq("phone", phone)
                .limit(1)
                .execute()
            )
        except Exception as exc:
            raise RepositoryError("Customer lookup failed") from exc
        rows = response.data or []
        return rows[0] if rows else None

    def find_customer_by_email(self, email: str) -> dict | None:
        """Return the first customer with this exact email, or None."""
        try:
            response = (
                self.client.table("customers")
                .select("*")
                .eq("email", email)
                .limit(1)
                .execute()
            )
        except Exception as exc:
            raise RepositoryError("Customer lookup failed") from exc
        rows = response.data or []
        return rows[0] if rows else None

    def create_customer(self, name: str, phone: str, email: str | None) -> dict:
        """Insert a customer row and return it (must include its id)."""
        try:
            response = (
                self.client.table("customers")
                .insert({"name": name, "phone": phone, "email": email})
                .execute()
            )
        except Exception as exc:
            raise RepositoryError("Customer creation failed") from exc
        rows = response.data or []
        if not rows or "id" not in rows[0]:
            raise RepositoryError("Customer creation failed")
        return rows[0]

    def get_customer(self, customer_id: str) -> dict | None:
        """Return a customer row by id, or None."""
        try:
            response = (
                self.client.table("customers")
                .select("*")
                .eq("id", customer_id)
                .limit(1)
                .execute()
            )
        except Exception as exc:
            raise RepositoryError("Customer lookup failed") from exc
        rows = response.data or []
        return rows[0] if rows else None

    def update_customer_email(self, customer_id: str, email: str) -> dict:
        """Update a customer's email address when collected during chat."""
        return self.update_customer_contact(customer_id, {"email": email})

    def find_customer_by_facebook_id(self, facebook_id: str) -> dict | None:
        """Return the first customer with this exact Facebook PSID, or None."""
        try:
            response = (
                self.client.table("customers")
                .select("*")
                .eq("facebook_id", facebook_id)
                .limit(1)
                .execute()
            )
        except Exception as exc:
            raise RepositoryError("Customer lookup failed") from exc
        rows = response.data or []
        return rows[0] if rows else None

    def create_facebook_customer(
        self, facebook_id: str, name: str | None = None
    ) -> dict:
        """Insert a customer row anchored by facebook_id (phone/email nullable)."""
        payload: dict = {"facebook_id": facebook_id}
        if name:
            payload["name"] = name
        try:
            response = self.client.table("customers").insert(payload).execute()
        except Exception as exc:
            raise RepositoryError("Customer creation failed") from exc
        rows = response.data or []
        if not rows or "id" not in rows[0]:
            raise RepositoryError("Customer creation failed")
        return rows[0]

    def update_customer_contact(self, customer_id: str, fields: dict) -> dict:
        """Update contact fields (name/phone/email) on a customer row."""
        allowed = {
            k: v
            for k, v in fields.items()
            if k in {"name", "phone", "email"} and v is not None
        }
        if not allowed:
            existing = self.get_customer(customer_id)
            if existing is None:
                raise RepositoryError("Customer lookup failed")
            return existing
        try:
            response = (
                self.client.table("customers")
                .update(allowed)
                .eq("id", customer_id)
                .execute()
            )
        except Exception as exc:
            raise RepositoryError("Customer update failed") from exc
        rows = response.data or []
        if not rows:
            raise RepositoryError("Customer update failed")
        return rows[0]

    # -- conversations ---------------------------------------------------------

    def find_active_conversation(
        self, customer_id: str, channel: str
    ) -> dict | None:
        """Return the newest 'active' conversation for a customer+channel.

        Closed and human_handoff threads are never returned: a new message
        starts a fresh active conversation instead of resurrecting one.
        """
        try:
            response = (
                self.client.table("conversations")
                .select("*")
                .eq("customer_id", customer_id)
                .eq("channel", channel)
                .eq("status", "active")
                .order("created_at", desc=True)
                .limit(1)
                .execute()
            )
        except Exception as exc:
            raise RepositoryError("Conversation lookup failed") from exc
        rows = response.data or []
        return rows[0] if rows else None

    def create_conversation(self, customer_id: str, channel: str) -> dict:
        """Insert an 'active' conversation row and return it."""
        try:
            response = (
                self.client.table("conversations")
                .insert(
                    {
                        "customer_id": customer_id,
                        "channel": channel,
                        "status": "active",
                    }
                )
                .execute()
            )
        except Exception as exc:
            raise RepositoryError("Conversation creation failed") from exc
        rows = response.data or []
        if not rows or "id" not in rows[0]:
            raise RepositoryError("Conversation creation failed")
        return rows[0]

    def get_conversation(self, conversation_id: str) -> dict | None:
        """Return a conversation row by id, or None when it does not exist."""
        try:
            response = (
                self.client.table("conversations")
                .select("*")
                .eq("id", conversation_id)
                .limit(1)
                .execute()
            )
        except Exception as exc:
            raise RepositoryError("Conversation lookup failed") from exc
        rows = response.data or []
        return rows[0] if rows else None

    def list_conversations(self, *, status: str | None = None) -> list[dict]:
        """Return conversations ordered by most recently updated first."""
        try:
            query = self.client.table("conversations").select("*")
            if status:
                query = query.eq("status", status)
            response = query.order("updated_at", desc=True).execute()
        except Exception as exc:
            raise RepositoryError("Conversation list failed") from exc
        return response.data or []

    def update_conversation_status(
        self, conversation_id: str, status: str
    ) -> dict:
        """Persist a status already validated by the service layer."""
        try:
            response = (
                self.client.table("conversations")
                .update({"status": status})
                .eq("id", conversation_id)
                .execute()
            )
        except Exception as exc:
            raise RepositoryError("Conversation update failed") from exc
        rows = response.data or []
        if not rows:
            raise RepositoryError("Conversation update failed")
        return rows[0]

    # -- messages (append-only history) ------------------------------------------

    def create_message(
        self, conversation_id: str, sender: str, message: str
    ) -> dict:
        """Append one message row and return it (must include its id)."""
        try:
            response = (
                self.client.table("messages")
                .insert(
                    {
                        "conversation_id": conversation_id,
                        "sender": sender,
                        "message": message,
                    }
                )
                .execute()
            )
        except Exception as exc:
            raise RepositoryError("Message creation failed") from exc
        rows = response.data or []
        if not rows or "id" not in rows[0]:
            raise RepositoryError("Message creation failed")
        return rows[0]

    def list_messages(self, conversation_id: str) -> list[dict]:
        """Return all messages in a conversation, oldest first."""
        try:
            response = (
                self.client.table("messages")
                .select("*")
                .eq("conversation_id", conversation_id)
                .order("created_at", desc=False)
                .execute()
            )
        except Exception as exc:
            raise RepositoryError("Message lookup failed") from exc
        return response.data or []

    # -- conversation drafts (Phase 4B backend state) -------------------------

    def get_draft(self, conversation_id: str) -> dict | None:
        """Return the backend draft state for a conversation, or None."""
        try:
            response = (
                self.client.table("conversation_drafts")
                .select("*")
                .eq("conversation_id", conversation_id)
                .limit(1)
                .execute()
            )
        except Exception as exc:
            raise RepositoryError("Draft lookup failed") from exc
        rows = response.data or []
        return rows[0] if rows else None

    def upsert_draft(self, conversation_id: str, payload: dict) -> dict:
        """Insert or update the backend draft state for a conversation."""
        row = {"conversation_id": conversation_id, **payload}
        try:
            response = (
                self.client.table("conversation_drafts")
                .upsert(row, on_conflict="conversation_id")
                .execute()
            )
        except Exception as exc:
            raise RepositoryError("Draft persistence failed") from exc
        rows = response.data or []
        if not rows:
            raise RepositoryError("Draft persistence failed")
        return rows[0]
