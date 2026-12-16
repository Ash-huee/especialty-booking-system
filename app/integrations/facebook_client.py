"""Facebook Messenger integration helpers (Phase 4D).

Provides:
* `verify_hub_signature`: timing-safe HMAC-SHA256 verification of Meta's
  `X-Hub-Signature-256` webhook header.
* `extract_messaging_events`: parses page webhook payloads into clean events,
  ignoring echo/delivery/read callbacks to prevent reply loops.
* `FacebookMessengerClient`: sends outbound text messages via the Meta
  Graph Send API using `httpx` without exposing credentials.
"""

import hashlib
import hmac

import httpx

from app.core.config import settings

MAX_MESSENGER_TEXT_LEN = 1900


class FacebookClientError(Exception):
    """Generic Messenger API failure (never includes tokens)."""


def verify_hub_signature(
    raw_body: bytes, signature_header: str | None, app_secret: str
) -> bool:
    """Return True iff `X-Hub-Signature-256` matches HMAC-SHA256(raw_body)."""
    if not app_secret or not signature_header:
        return False
    header = signature_header.strip()
    if not header.startswith("sha256="):
        return False
    expected = hmac.new(
        app_secret.encode("utf-8"), raw_body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(f"sha256={expected}", header)


def extract_messaging_events(payload: dict) -> list[dict]:
    """Extract incoming user text/postback/attachment events from a Page webhook."""
    if not isinstance(payload, dict) or payload.get("object") != "page":
        return []
    events: list[dict] = []
    for entry in payload.get("entry") or []:
        if not isinstance(entry, dict):
            continue
        for event in entry.get("messaging") or []:
            if not isinstance(event, dict):
                continue
            sender = event.get("sender") or {}
            psid = (sender.get("id") or "").strip()
            if not psid:
                continue
            msg = event.get("message")
            if isinstance(msg, dict):
                if msg.get("is_echo"):
                    continue
                text = (msg.get("text") or "").strip() or None
                has_attachments = bool(msg.get("attachments"))
                if text or has_attachments:
                    events.append(
                        {
                            "sender_psid": psid,
                            "message_id": msg.get("mid"),
                            "text": text,
                            "has_unsupported_attachment": bool(
                                has_attachments and not text
                            ),
                        }
                    )
                continue
            postback = event.get("postback")
            if isinstance(postback, dict):
                text = (
                    (postback.get("title") or "").strip()
                    or (postback.get("payload") or "").strip()
                    or None
                )
                if text:
                    events.append(
                        {
                            "sender_psid": psid,
                            "message_id": None,
                            "text": text,
                            "has_unsupported_attachment": False,
                        }
                    )
    return events


def split_messenger_text(
    text: str, limit: int = MAX_MESSENGER_TEXT_LEN
) -> list[str]:
    """Split text into chunks within Messenger's 2000-char message limit."""
    clean = (text or "").strip()
    if not clean:
        return []
    if len(clean) <= limit:
        return [clean]
    chunks: list[str] = []
    remaining = clean
    while len(remaining) > limit:
        split_at = remaining.rfind("\n", 0, limit)
        if split_at <= 0:
            split_at = remaining.rfind(" ", 0, limit)
        if split_at <= 0:
            split_at = limit
        chunks.append(remaining[:split_at].rstrip())
        remaining = remaining[split_at:].lstrip()
    if remaining:
        chunks.append(remaining)
    return chunks


class FacebookMessengerClient:
    """Thin Meta Graph Send API wrapper using httpx."""

    def __init__(
        self,
        page_access_token: str | None = None,
        graph_version: str | None = None,
        timeout: float = 10.0,
    ) -> None:
        token = (
            page_access_token
            if page_access_token is not None
            else settings.FACEBOOK_PAGE_ACCESS_TOKEN
        )
        if not token:
            raise FacebookClientError("Facebook Page access token is not configured.")
        version = graph_version or settings.FACEBOOK_GRAPH_API_VERSION or "v22.0"
        self._endpoint = f"https://graph.facebook.com/{version}/me/messages"
        self._token = token
        self._timeout = timeout

    def send_text_message(self, recipient_psid: str, text: str) -> None:
        """Send one or more text chunks to a Messenger PSID."""
        chunks = split_messenger_text(text)
        if not chunks:
            return
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
        }
        for chunk in chunks:
            body = {
                "recipient": {"id": recipient_psid},
                "messaging_type": "RESPONSE",
                "message": {"text": chunk},
            }
            try:
                response = httpx.post(
                    self._endpoint,
                    headers=headers,
                    json=body,
                    timeout=self._timeout,
                )
            except Exception as exc:
                raise FacebookClientError("Facebook Send API request failed.") from exc
            if response.status_code >= 400:
                raise FacebookClientError(
                    f"Facebook Send API returned HTTP {response.status_code}."
                )


def get_facebook_client() -> FacebookMessengerClient | None:
    """Return a configured FacebookMessengerClient, or None when unset."""
    if not settings.is_facebook_send_configured():
        return None
    return FacebookMessengerClient()
