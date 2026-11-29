"""Isolated FastAPI webhook routes for Meta's official Instagram integration (Phase 2)."""

from __future__ import annotations

import json
import logging

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import PlainTextResponse

from app.integrations.instagram_client import (
    InstagramSignatureError,
    require_valid_meta_webhook_signature,
)
from app.integrations.instagram_config import (
    InstagramConfigurationError,
    InstagramSettings,
    get_instagram_settings,
)
from app.integrations.instagram_webhook import (
    BoundedWebhookEventDeduplicator,
    InstagramWebhookAckResponse,
    InstagramWebhookVerificationError,
    parse_instagram_webhook_payload,
    verify_webhook_challenge,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/integrations/instagram", tags=["instagram-webhook"])

_webhook_deduplicator = BoundedWebhookEventDeduplicator()


def reset_instagram_webhook_deduplicator() -> None:
    """Clear the in-memory webhook deduplication cache (used in tests)."""
    _webhook_deduplicator.reset()


def _require_enabled_webhook_settings() -> InstagramSettings:
    settings = get_instagram_settings()
    if not settings.webhook_enabled:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Instagram webhook integration is disabled.",
        )
    return settings


@router.get("/webhook", response_class=PlainTextResponse)
def verify_instagram_webhook(
    hub_mode: str | None = Query(default=None, alias="hub.mode"),
    hub_verify_token: str | None = Query(default=None, alias="hub.verify_token"),
    hub_challenge: str | None = Query(default=None, alias="hub.challenge"),
) -> PlainTextResponse:
    """Handle Meta webhook subscription verification challenge without leaking secrets."""
    settings = _require_enabled_webhook_settings()

    try:
        challenge = verify_webhook_challenge(
            mode=hub_mode,
            verify_token=hub_verify_token,
            challenge=hub_challenge,
            expected_verify_token=settings.webhook_verify_token,
        )
    except InstagramConfigurationError as exc:
        logger.warning(
            "Instagram webhook verification unavailable: verify token is not configured."
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Instagram webhook verification is not configured.",
        ) from exc
    except InstagramWebhookVerificationError as exc:
        logger.warning(
            "Instagram webhook verification rejected mode_valid=%s.",
            hub_mode == "subscribe",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Webhook verification failed.",
        ) from exc

    logger.info("Instagram webhook verification succeeded.")
    return PlainTextResponse(content=challenge, status_code=status.HTTP_200_OK)


@router.post("/webhook", response_model=InstagramWebhookAckResponse)
async def receive_instagram_webhook(request: Request) -> InstagramWebhookAckResponse:
    """Verify Meta webhook HMAC-SHA256 signature and safely acknowledge events (no auto-reply)."""
    settings = _require_enabled_webhook_settings()

    if not settings.has_app_secret:
        logger.warning(
            "Instagram webhook POST unavailable: app secret is not configured."
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Instagram webhook signature verification is not configured.",
        )

    raw_body = await request.body()

    try:
        require_valid_meta_webhook_signature(
            raw_body=raw_body,
            signature_header=request.headers.get("x-hub-signature-256"),
            app_secret=settings.app_secret,
        )
    except InstagramSignatureError as exc:
        logger.warning("Instagram webhook POST rejected due to invalid or missing signature.")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid or missing X-Hub-Signature-256.",
        ) from exc

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        logger.warning("Instagram webhook POST rejected due to malformed JSON body.")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Malformed JSON webhook payload.",
        ) from exc

    parsed = parse_instagram_webhook_payload(
        payload,
        deduplicator=_webhook_deduplicator,
    )

    logger.info(
        "Instagram webhook event acknowledged object=%s received_messages=%d ignored_echoes=%d ignored_non_messages=%d ignored_unknown=%d duplicates_skipped=%d",
        parsed.object_type or "unknown",
        len(parsed.events),
        parsed.ignored_echoes,
        parsed.ignored_non_messages,
        parsed.ignored_unknown,
        parsed.duplicates_skipped,
    )

    return InstagramWebhookAckResponse(
        status="ok",
        received_messages=len(parsed.events),
        ignored_echoes=parsed.ignored_echoes,
        ignored_non_messages=parsed.ignored_non_messages,
        ignored_unknown=parsed.ignored_unknown,
        duplicates_skipped=parsed.duplicates_skipped,
    )
