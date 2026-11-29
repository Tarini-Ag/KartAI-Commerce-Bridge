"""Isolated FastAPI webhook routes for Meta's official Instagram integration (Phases 2-3)."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status
from fastapi.responses import PlainTextResponse
from sqlalchemy.orm import Session

from app.integrations.instagram_client import (
    InstagramMessagingClient,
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
logger.setLevel(logging.INFO)
if not logger.handlers and not logging.getLogger().handlers:
    _console_handler = logging.StreamHandler()
    _console_handler.setLevel(logging.INFO)
    _console_handler.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))
    logger.addHandler(_console_handler)

router = APIRouter(prefix="/integrations/instagram", tags=["instagram-webhook"])

_webhook_deduplicator = BoundedWebhookEventDeduplicator()


def reset_instagram_webhook_deduplicator() -> None:
    """Clear the in-memory webhook deduplication cache (used in tests)."""
    _webhook_deduplicator.reset()


def get_instagram_session_factory() -> Callable[[], Session]:
    """Dependency providing the DB session factory for background Instagram processing."""
    from app.db import SessionLocal

    return SessionLocal


def get_instagram_messaging_client_factory() -> Callable[
    [InstagramSettings], InstagramMessagingClient
]:
    """Dependency providing an InstagramMessagingClient factory (overridable in tests)."""

    def _factory(settings: InstagramSettings) -> InstagramMessagingClient:
        return InstagramMessagingClient(settings=settings)

    return _factory


def get_instagram_assistant_provider_override() -> Any:
    """Dependency hook allowing tests to inject a deterministic AssistantProvider."""
    return None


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
async def receive_instagram_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    session_factory: Callable[[], Session] = Depends(get_instagram_session_factory),
    messaging_client_factory: Callable[[InstagramSettings], InstagramMessagingClient] = Depends(
        get_instagram_messaging_client_factory
    ),
    provider_override: Any = Depends(get_instagram_assistant_provider_override),
) -> InstagramWebhookAckResponse:
    """Verify Meta webhook HMAC-SHA256 signature, acknowledge quickly, and queue live DM replies."""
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

    auto_reply_queued = bool(settings.auto_reply_enabled and parsed.events)
    if auto_reply_queued:
        from app.integrations.instagram_service import process_instagram_webhook_events

        background_tasks.add_task(
            process_instagram_webhook_events,
            events=parsed.events,
            settings=settings,
            session_factory=session_factory,
            messaging_client=messaging_client_factory(settings),
            provider_override=provider_override,
        )

    with_sender_id = sum(1 for event in parsed.events if event.sender_id)
    with_message_id = sum(1 for event in parsed.events if event.message_id)
    with_text = sum(1 for event in parsed.events if event.text)

    logger.info(
        "Instagram webhook event acknowledged object=%s received_messages=%d ignored_echoes=%d ignored_non_messages=%d ignored_unknown=%d duplicates_skipped=%d with_sender_id=%d with_message_id=%d with_text=%d auto_reply_queued=%s",
        parsed.object_type or "unknown",
        len(parsed.events),
        parsed.ignored_echoes,
        parsed.ignored_non_messages,
        parsed.ignored_unknown,
        parsed.duplicates_skipped,
        with_sender_id,
        with_message_id,
        with_text,
        auto_reply_queued,
    )

    return InstagramWebhookAckResponse(
        status="ok",
        received_messages=len(parsed.events),
        ignored_echoes=parsed.ignored_echoes,
        ignored_non_messages=parsed.ignored_non_messages,
        ignored_unknown=parsed.ignored_unknown,
        duplicates_skipped=parsed.duplicates_skipped,
    )
