"""Webhook routes (Phase 4D: Facebook Messenger).

Handles Meta webhook verification (`GET /webhooks/facebook`) and verified
incoming Messenger events (`POST /webhooks/facebook`), delegating all
understanding to Gemini and all business decisions to Python.
"""

import hmac
import json
import logging

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from app.core.config import settings
from app.integrations import facebook_client, gemini_client, supabase_client
from app.integrations.booking_repository import SupabaseBookingRepository
from app.integrations.conversation_repository import ConversationRepository
from app.integrations.facebook_client import (
    FacebookClientError,
    extract_messaging_events,
    verify_hub_signature,
)
from app.models.conversation import AIConversationMessageResult
from app.services import ai_conversation_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


def get_conversation_repository():
    """Build the production conversation repository (monkeypatched in tests)."""
    client = supabase_client.get_supabase_client()
    if client is None:
        return None
    return ConversationRepository(client)


def get_booking_repository():
    """Build the production booking repository (monkeypatched in tests)."""
    client = supabase_client.get_supabase_client()
    if client is None:
        return None
    return SupabaseBookingRepository(client)


def get_gemini():
    """Build the production Gemini client (monkeypatched in tests)."""
    return gemini_client.get_gemini_client()


def get_messenger_client():
    """Build the production Facebook Messenger client (monkeypatched in tests)."""
    return facebook_client.get_facebook_client()


@router.get("/facebook")
def verify_facebook_webhook(
    hub_mode: str | None = Query(default=None, alias="hub.mode"),
    hub_verify_token: str | None = Query(default=None, alias="hub.verify_token"),
    hub_challenge: str | None = Query(default=None, alias="hub.challenge"),
):
    """Meta webhook subscription verification handshake."""
    if not settings.FACEBOOK_VERIFY_TOKEN:
        return JSONResponse(
            status_code=503,
            content={
                "status": "error",
                "detail": "Facebook webhook verify token is not configured",
            },
        )
    if (
        hub_mode == "subscribe"
        and hub_verify_token is not None
        and hub_challenge is not None
        and hmac.compare_digest(hub_verify_token, settings.FACEBOOK_VERIFY_TOKEN)
    ):
        return PlainTextResponse(content=hub_challenge, status_code=200)
    return JSONResponse(
        status_code=403,
        content={"status": "error", "detail": "Webhook verification failed."},
    )


@router.post("/facebook")
async def receive_facebook_webhook(request: Request) -> JSONResponse:
    """Verify X-Hub-Signature-256 and process incoming Messenger events."""
    if not settings.FACEBOOK_APP_SECRET:
        return JSONResponse(
            status_code=503,
            content={
                "status": "error",
                "detail": "Facebook app secret is not configured",
            },
        )

    raw_body = await request.body()
    sig_header = request.headers.get("X-Hub-Signature-256")
    if not verify_hub_signature(raw_body, sig_header, settings.FACEBOOK_APP_SECRET):
        return JSONResponse(
            status_code=403,
            content={"status": "error", "detail": "Invalid webhook signature."},
        )

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception:
        return JSONResponse(
            status_code=400,
            content={"status": "error", "detail": "Invalid JSON payload."},
        )

    if not isinstance(payload, dict) or payload.get("object") != "page":
        return JSONResponse(
            status_code=200,
            content={"status": "ignored", "processed": 0},
        )

    events = extract_messaging_events(payload)
    if not events:
        return JSONResponse(
            status_code=200,
            content={"status": "ok", "processed": 0},
        )

    conv_repo = get_conversation_repository()
    book_repo = get_booking_repository()
    if conv_repo is None or book_repo is None:
        return JSONResponse(
            status_code=503,
            content={
                "status": "error",
                "detail": "Conversation service is not configured",
            },
        )
    gemini = get_gemini()
    if gemini is None:
        return JSONResponse(
            status_code=503,
            content={
                "status": "error",
                "detail": "Gemini AI service is not configured",
            },
        )
    messenger = get_messenger_client()

    processed = 0
    replies_sent = 0
    for event in events:
        psid = event["sender_psid"]
        if event["has_unsupported_attachment"]:
            result = ai_conversation_service.handle_facebook_unsupported_attachment(
                facebook_id=psid,
                conversation_repo=conv_repo,
            )
        else:
            result = ai_conversation_service.handle_facebook_message(
                facebook_id=psid,
                message_text=event["text"] or "",
                conversation_repo=conv_repo,
                booking_repo=book_repo,
                gemini_client=gemini,
            )
        processed += 1
        if isinstance(result, AIConversationMessageResult) and messenger is not None:
            try:
                messenger.send_text_message(psid, result.reply)
                replies_sent += 1
            except FacebookClientError:
                logger.exception("Failed sending Facebook Messenger reply")

    return JSONResponse(
        status_code=200,
        content={
            "status": "ok",
            "processed": processed,
            "replies_sent": replies_sent,
        },
    )
