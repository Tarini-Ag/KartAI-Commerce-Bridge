"""Isolated live Instagram DM commerce handler (Phase 3)."""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

if TYPE_CHECKING:
    from app.assistant.service import ConversationMessage
    from app.integrations.instagram_checkout import InstagramCheckoutDraft
from app.integrations.instagram_client import (
    MAX_INSTAGRAM_TEXT_BYTES,
    InstagramIntegrationError,
    InstagramMessagingClient,
    truncate_utf8_text,
)
from app.integrations.instagram_config import (
    InstagramSettings,
    get_instagram_settings,
)
from app.integrations.instagram_webhook import InstagramIncomingMessageEvent
from app.models.channel import Channel
from app.models.conversation import Conversation
from app.models.customer import Customer
from app.models.message import Message
from app.models.order import Order
from app.models.store import Store

logger = logging.getLogger(__name__)

_CHECKOUT_INTENT_PATTERN = re.compile(
    r"\b(?:place\s+(?:an?\s+)?order|checkout|check\s+out|confirm\s+(?:my\s+)?order|"
    r"complete\s+(?:my\s+)?(?:order|purchase)|how\s+(?:do\s+i|to)\s+(?:order|checkout|pay))\b",
    re.IGNORECASE,
)

_ATTACHMENT_FALLBACK_REPLY = (
    "Thanks for reaching out! I currently support text messages on Instagram DM. "
    "Please type a product name (for example, \"Show me silver earrings under 500\"), "
    "ask about stock availability, or share an order number to track your order."
)

_STOREFRONT_CHECKOUT_NOTE = (
    "To place an order, please complete checkout on our online storefront."
)


class InstagramEventProcessingOutcome(BaseModel):
    """Secret-free, PII-free outcome summary for one processed webhook event."""

    model_config = ConfigDict(frozen=True)

    status: Literal[
        "replied",
        "send_failed",
        "duplicate_skipped",
        "account_mismatch",
        "misconfigured",
        "auto_reply_disabled",
    ]
    conversation_id: uuid.UUID | None = None
    assistant_mode: str | None = None
    delivery_status: str | None = None
    reply_utf8_bytes: int = 0


def _parse_event_timestamp(raw_timestamp: int | str | None) -> datetime:
    if raw_timestamp is None:
        return datetime.now(timezone.utc)
    try:
        numeric = int(raw_timestamp)
    except (TypeError, ValueError):
        return datetime.now(timezone.utc)

    if numeric <= 0:
        return datetime.now(timezone.utc)
    seconds = numeric / 1000.0 if numeric > 1_000_000_000_000 else float(numeric)
    try:
        return datetime.fromtimestamp(seconds, tz=timezone.utc)
    except (OSError, OverflowError, ValueError):
        return datetime.now(timezone.utc)


def _is_event_for_configured_account(
    event: InstagramIncomingMessageEvent,
    configured_account_id: str,
) -> bool:
    if not event.sender_id or event.sender_id == configured_account_id:
        return False

    if event.entry_id is not None and event.entry_id != configured_account_id:
        return False
    if event.recipient_id is not None and event.recipient_id != configured_account_id:
        return False

    return (
        event.entry_id == configured_account_id
        or event.recipient_id == configured_account_id
    )


def _resolve_or_create_live_channel(
    db: Session,
    *,
    store_id: uuid.UUID,
    business_account_id: str,
) -> Channel | None:
    existing = db.scalar(
        select(Channel).where(
            Channel.provider == "instagram",
            Channel.external_account_id == business_account_id,
        )
    )
    if existing is not None:
        if existing.store_id != store_id:
            logger.warning(
                "Instagram live channel belongs to a different store; refusing cross-store access."
            )
            return None
        return existing

    channel = Channel(
        store_id=store_id,
        provider="instagram",
        external_account_id=business_account_id,
        display_name="Instagram Live Messaging",
        handle_or_phone=None,
        status="connected",
        metadata_json={"live_integration": True, "auth_path": "unified_login"},
    )
    try:
        with db.begin_nested():
            db.add(channel)
            db.flush()
        return channel
    except IntegrityError:
        recovered = db.scalar(
            select(Channel).where(
                Channel.provider == "instagram",
                Channel.external_account_id == business_account_id,
            )
        )
        if recovered is not None and recovered.store_id == store_id:
            return recovered
        return None


def _resolve_or_create_igsid_customer(
    db: Session,
    *,
    store_id: uuid.UUID,
    sender_id: str,
) -> Customer:
    scoped_instagram_id = f"igsid:{sender_id}"
    existing = db.scalar(
        select(Customer).where(
            Customer.store_id == store_id,
            Customer.instagram_id == scoped_instagram_id,
        )
    )
    if existing is not None:
        return existing

    suffix = sender_id[-4:] if len(sender_id) >= 4 else sender_id
    customer = Customer(
        store_id=store_id,
        name=f"Instagram Buyer {suffix}",
        instagram_id=scoped_instagram_id,
        metadata_json={"source": "instagram_live_webhook", "auth_path": "unified_login"},
    )
    try:
        with db.begin_nested():
            db.add(customer)
            db.flush()
        return customer
    except IntegrityError:
        recovered = db.scalar(
            select(Customer).where(
                Customer.store_id == store_id,
                Customer.instagram_id == scoped_instagram_id,
            )
        )
        if recovered is not None:
            return recovered
        raise


def _resolve_or_create_live_conversation(
    db: Session,
    *,
    store_id: uuid.UUID,
    channel_id: uuid.UUID,
    customer_id: uuid.UUID,
    sender_id: str,
    sent_at: datetime,
) -> Conversation:
    external_thread_id = f"ig-live:{sender_id}"
    existing = db.scalar(
        select(Conversation).where(
            Conversation.store_id == store_id,
            Conversation.channel_id == channel_id,
            Conversation.platform == "instagram",
            Conversation.external_thread_id == external_thread_id,
        )
    )
    if existing is not None:
        if existing.status != "open":
            existing.status = "open"
            db.flush()
        return existing

    conversation = Conversation(
        store_id=store_id,
        channel_id=channel_id,
        customer_id=customer_id,
        platform="instagram",
        external_thread_id=external_thread_id,
        status="open",
        last_message_at=sent_at,
    )
    try:
        with db.begin_nested():
            db.add(conversation)
            db.flush()
        return conversation
    except IntegrityError:
        recovered = db.scalar(
            select(Conversation).where(
                Conversation.store_id == store_id,
                Conversation.channel_id == channel_id,
                Conversation.platform == "instagram",
                Conversation.external_thread_id == external_thread_id,
            )
        )
        if recovered is not None:
            return recovered
        raise


def _format_stock_summary(item: dict[str, Any]) -> str:
    stock_status = str(item.get("stock_status") or "unknown")
    avail = item.get("available_quantity")
    if stock_status == "out_of_stock" or avail == 0:
        return "Out of stock"
    if stock_status == "low_stock" and avail is not None:
        return f"Low stock ({avail} left)"
    if stock_status == "in_stock" and avail is not None:
        return f"In stock ({avail} available)"
    return "Availability untracked"


def _format_plain_text_catalog_reply(
    *,
    store_name: str,
    cards: list[dict[str, Any]],
    max_price: Any = None,
) -> str:
    from app.services.buyer_commerce import format_currency_amount

    price_note = f" under {max_price}" if max_price is not None else ""
    header = f"Active products from {store_name}{price_note}:"
    footer = f"\n\n{_STOREFRONT_CHECKOUT_NOTE}"
    footer_bytes = len(footer.encode("utf-8"))

    lines = [header]
    used_bytes = len(header.encode("utf-8"))

    for idx, item in enumerate(cards[:5], start=1):
        price_str = format_currency_amount(
            item["price"], str(item.get("currency") or "INR")
        )
        stock_note = _format_stock_summary(item)
        line = f"{idx}. {item['name']} — {price_str} ({stock_note})"
        line_bytes = len(f"\n{line}".encode("utf-8"))
        if used_bytes + line_bytes + footer_bytes > MAX_INSTAGRAM_TEXT_BYTES:
            break
        lines.append(line)
        used_bytes += line_bytes

    return truncate_utf8_text("\n".join(lines) + footer, max_bytes=MAX_INSTAGRAM_TEXT_BYTES)


def _load_prior_history(
    db: Session,
    *,
    conversation_id: uuid.UUID,
) -> tuple[list[ConversationMessage], InstagramCheckoutDraft | None]:
    from app.assistant.service import MAX_HISTORY_MESSAGES, ConversationMessage
    from app.integrations.instagram_checkout import load_checkout_draft_from_payload

    rows = db.execute(
        select(Message.direction, Message.body, Message.payload_json)
        .where(
            Message.conversation_id == conversation_id,
            Message.body.is_not(None),
        )
        .order_by(Message.sent_at.desc(), Message.created_at.desc(), Message.id.desc())
        .limit(MAX_HISTORY_MESSAGES)
    ).all()

    active_draft: InstagramCheckoutDraft | None = None
    for direction, _, payload_json in rows:
        if direction == "outbound":
            active_draft = load_checkout_draft_from_payload(payload_json)
            break

    history = [
        ConversationMessage(
            role="user" if direction == "inbound" else "assistant",
            content=body,
        )
        for direction, body, _ in reversed(rows)
        if body and body.strip()
    ]
    return history, active_draft


async def _generate_instagram_reply(
    *,
    db: Session,
    store: Store,
    channel: Channel,
    conversation: Conversation,
    customer: Customer,
    prior_history: list[ConversationMessage],
    active_checkout_draft: InstagramCheckoutDraft | None,
    event: InstagramIncomingMessageEvent,
    provider_override: Any,
) -> tuple[str, str, dict[str, Any], InstagramCheckoutDraft | None]:
    from app.assistant.permissions import AssistantError
    from app.assistant.schemas import AssistantContext, TrackOrderInput
    from app.assistant.service import run_assistant_turn
    from app.assistant.tools import track_order
    from app.integrations.instagram_checkout import handle_instagram_checkout_turn
    from app.services.buyer_commerce import (
        ORDER_NUMBER_PATTERN,
        ORDER_TRACKING_INTENT_PATTERN,
        classify_assistant_failure,
        extract_search_intent,
        format_tracked_order_reply,
        resolve_buyer_assistant_provider,
        run_buyer_catalog_search,
    )

    customer_id = customer.id
    cleaned_text = (event.text or "").strip()
    if not cleaned_text:
        if event.has_attachments:
            return (
                truncate_utf8_text(_ATTACHMENT_FALLBACK_REPLY),
                "attachment_fallback",
                {"has_attachments": True},
                active_checkout_draft,
            )
        return (
            truncate_utf8_text(
                "Hi! Ask me to find products, check live stock, or track an existing order. "
                f"{_STOREFRONT_CHECKOUT_NOTE}"
            ),
            "empty_fallback",
            {},
            active_checkout_draft,
        )

    checkout_turn = handle_instagram_checkout_turn(
        db=db,
        store=store,
        channel=channel,
        conversation=conversation,
        customer=customer,
        active_draft=active_checkout_draft,
        message_text=cleaned_text,
    )
    if checkout_turn is not None:
        return checkout_turn

    buyer_ctx = AssistantContext(
        store_id=store.id,
        role="buyer",
        customer_id=customer_id,
    )
    checkout_requested = bool(
        _CHECKOUT_INTENT_PATTERN.search(cleaned_text)
        and not ORDER_NUMBER_PATTERN.search(cleaned_text)
        and not ORDER_TRACKING_INTENT_PATTERN.search(cleaned_text)
    )

    llm_started = time.perf_counter()
    timeout_seconds = 5.0
    try:
        active_provider, timeout_seconds = resolve_buyer_assistant_provider(
            provider_override
        )
        llm_result = await asyncio.wait_for(
            run_assistant_turn(
                db=db,
                context=buyer_ctx,
                user_message=cleaned_text,
                history=prior_history,
                provider=active_provider,
            ),
            timeout=timeout_seconds,
        )
        reply = llm_result.message.strip()
        if checkout_requested and "storefront" not in reply.lower():
            reply = f"{reply}\n\n{_STOREFRONT_CHECKOUT_NOTE}".strip()
        return (
            truncate_utf8_text(reply, max_bytes=MAX_INSTAGRAM_TEXT_BYTES),
            "llm",
            {
                "provider": llm_result.provider,
                "model": llm_result.model,
                "iterations": llm_result.iterations,
            },
            active_checkout_draft,
        )
    except Exception as exc:  # noqa: BLE001
        failure_category = classify_assistant_failure(exc)
        provider_latency_ms = int(round((time.perf_counter() - llm_started) * 1000))
        logger.warning(
            "Instagram assistant fallback triggered store_id=%s failure_category=%s error_type=%s provider_latency_ms=%d timeout_seconds=%.2f",
            store.id,
            failure_category,
            type(exc).__name__,
            provider_latency_ms,
            timeout_seconds,
        )

    order_match = ORDER_NUMBER_PATTERN.search(cleaned_text)
    _, min_price, max_price, explicit_browse = extract_search_intent(cleaned_text)

    if order_match:
        order_number = order_match.group(1).upper()
        try:
            tracked = track_order(
                db,
                buyer_ctx,
                TrackOrderInput(order_number=order_number),
                verified_store=store,
            )
            return (
                truncate_utf8_text(format_tracked_order_reply(tracked)),
                "tool_fallback",
                {"action": "track_order"},
                active_checkout_draft,
            )
        except AssistantError:
            return (
                truncate_utf8_text(
                    f"No order matching '#{order_number}' was found for this Instagram account. "
                    "If you ordered via our storefront or WhatsApp, please check your order confirmation there."
                ),
                "tool_fallback",
                {"action": "track_order_not_found"},
                active_checkout_draft,
            )

    if ORDER_TRACKING_INTENT_PATTERN.search(cleaned_text):
        latest_order_number = db.scalar(
            select(Order.order_number)
            .where(
                Order.store_id == store.id,
                Order.customer_id == customer_id,
            )
            .order_by(
                Order.placed_at.desc(),
                Order.created_at.desc(),
                Order.id.desc(),
            )
            .limit(1)
        )
        if latest_order_number:
            tracked = track_order(
                db,
                buyer_ctx,
                TrackOrderInput(order_number=latest_order_number),
                verified_store=store,
            )
            return (
                truncate_utf8_text(format_tracked_order_reply(tracked)),
                "tool_fallback",
                {"action": "track_latest_order"},
                active_checkout_draft,
            )
        return (
            truncate_utf8_text(
                "No orders linked to this Instagram account were found yet. "
                "Ask me to search our products, or visit our online storefront to place an order!"
            ),
            "tool_fallback",
            {"action": "no_orders_found"},
            active_checkout_draft,
        )

    cards = run_buyer_catalog_search(
        db,
        store_id=store.id,
        customer_id=customer_id,
        raw_message=cleaned_text,
        verified_store=store,
    )
    if cards:
        return (
            _format_plain_text_catalog_reply(
                store_name=store.name,
                cards=cards,
                max_price=max_price,
            ),
            "tool_fallback",
            {"action": "catalog_search", "result_count": len(cards)},
            active_checkout_draft,
        )

    if checkout_requested:
        return (
            truncate_utf8_text(
                "Tell me which product and quantity you'd like to order (e.g., \"I want 2 handcrafted leather juttis\"), "
                f"or {_STOREFRONT_CHECKOUT_NOTE[0].lower()}{_STOREFRONT_CHECKOUT_NOTE[1:]}"
            ),
            "checkout_prompt",
            {"action": "checkout_prompt"},
            active_checkout_draft,
        )

    if explicit_browse or min_price is not None or max_price is not None:
        return (
            truncate_utf8_text(
                "No active products matched your search. Try a broader keyword or ask \"Show me all products\". "
                f"{_STOREFRONT_CHECKOUT_NOTE}"
            ),
            "tool_fallback",
            {"action": "catalog_empty"},
            active_checkout_draft,
        )

    return (
        truncate_utf8_text(
            "Hi! I can help you browse products (e.g., \"Show me silver earrings under 500\"), "
            "check live stock, place an order (e.g., \"I want 2 silver earrings\"), or track an existing order. "
            f"{_STOREFRONT_CHECKOUT_NOTE}"
        ),
        "provider_unavailable",
        {"action": "capability_prompt"},
        active_checkout_draft,
    )


async def process_single_instagram_event(
    *,
    db: Session,
    event: InstagramIncomingMessageEvent,
    settings: InstagramSettings,
    messaging_client: InstagramMessagingClient,
    provider_override: Any = None,
) -> InstagramEventProcessingOutcome:
    """Persist an inbound IG DM event, generate a buyer reply, send it, and record delivery."""
    if not settings.auto_reply_enabled:
        return InstagramEventProcessingOutcome(status="auto_reply_disabled")

    if (
        settings.store_id is None
        or "INSTAGRAM_STORE_ID" in settings.invalid_fields
        or not settings.has_business_account_id
        or (settings.business_account_id or "").strip().lower() == "me"
    ):
        logger.warning(
            "Instagram live message skipped: authoritative store or account configuration is incomplete."
        )
        return InstagramEventProcessingOutcome(status="misconfigured")

    configured_account_id = settings.business_account_id or ""
    if not _is_event_for_configured_account(event, configured_account_id):
        logger.warning(
            "Instagram live message rejected: incoming account identifier did not match configured account."
        )
        return InstagramEventProcessingOutcome(status="account_mismatch")

    store = db.scalar(select(Store).where(Store.id == settings.store_id))
    if store is None:
        logger.warning(
            "Instagram live message skipped: configured store_id=%s does not exist.",
            settings.store_id,
        )
        return InstagramEventProcessingOutcome(status="misconfigured")

    channel = _resolve_or_create_live_channel(
        db,
        store_id=store.id,
        business_account_id=configured_account_id,
    )
    if channel is None:
        return InstagramEventProcessingOutcome(status="misconfigured")

    assert event.sender_id is not None  # verified by _is_event_for_configured_account
    customer = _resolve_or_create_igsid_customer(
        db,
        store_id=store.id,
        sender_id=event.sender_id,
    )
    inbound_sent_at = _parse_event_timestamp(event.timestamp)
    conversation = _resolve_or_create_live_conversation(
        db,
        store_id=store.id,
        channel_id=channel.id,
        customer_id=customer.id,
        sender_id=event.sender_id,
        sent_at=inbound_sent_at,
    )

    prior_history, active_checkout_draft = _load_prior_history(
        db, conversation_id=conversation.id
    )

    cleaned_body = (event.text or "").strip()
    inbound_body = cleaned_body or (
        "[Attachment received]" if event.has_attachments else "[Message received]"
    )
    inbound_type = (
        "attachment" if not cleaned_body and event.has_attachments else "text"
    )

    inbound_msg = Message(
        store_id=store.id,
        conversation_id=conversation.id,
        platform="instagram",
        direction="inbound",
        sender_type="customer",
        message_type=inbound_type,
        external_message_id=event.message_id,
        body=inbound_body,
        payload_json={
            "source": "instagram_live_webhook",
            "source_format": event.source_format,
            "has_attachments": event.has_attachments,
        },
        sent_at=inbound_sent_at,
    )
    conversation.last_message_at = inbound_sent_at
    db.add(inbound_msg)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        logger.info(
            "Instagram live message deduplicated at database layer store_id=%s conversation_id=%s.",
            store.id,
            conversation.id,
        )
        return InstagramEventProcessingOutcome(
            status="duplicate_skipped",
            conversation_id=conversation.id,
        )

    reply_text, assistant_mode, reply_meta, next_checkout_draft = (
        await _generate_instagram_reply(
            db=db,
            store=store,
            channel=channel,
            conversation=conversation,
            customer=customer,
            prior_history=prior_history,
            active_checkout_draft=active_checkout_draft,
            event=event,
            provider_override=provider_override,
        )
    )
    reply_text = truncate_utf8_text(reply_text, max_bytes=MAX_INSTAGRAM_TEXT_BYTES)
    reply_utf8_bytes = len(reply_text.encode("utf-8"))

    delivery_status = "sent"
    provider_message_id: str | None = None
    delivery_meta: dict[str, Any] = {}

    if not settings.has_access_token:
        delivery_status = "failed"
        delivery_meta = {"error_type": "InstagramConfigurationError"}
        logger.warning(
            "Instagram outbound reply skipped: access token is not configured store_id=%s conversation_id=%s.",
            store.id,
            conversation.id,
        )
    else:
        try:
            send_result = await messaging_client.send_text_message(
                recipient_igsid=event.sender_id,
                text=reply_text,
            )
            provider_message_id = send_result.message_id
        except InstagramIntegrationError as exc:
            delivery_status = "failed"
            delivery_meta = {
                "error_type": type(exc).__name__,
                "status_code": getattr(exc, "status_code", None),
                "error_code": getattr(exc, "error_code", None),
            }
            logger.error(
                "Instagram outbound reply failed store_id=%s conversation_id=%s error_type=%s status_code=%s error_code=%s",
                store.id,
                conversation.id,
                type(exc).__name__,
                getattr(exc, "status_code", None),
                getattr(exc, "error_code", None),
            )

    outbound_sent_at = datetime.now(timezone.utc)
    if outbound_sent_at <= inbound_sent_at:
        outbound_sent_at = inbound_sent_at + timedelta(microseconds=1)

    outbound_msg = Message(
        store_id=store.id,
        conversation_id=conversation.id,
        platform="instagram",
        direction="outbound",
        sender_type="ai",
        message_type="text",
        external_message_id=provider_message_id,
        body=reply_text,
        payload_json={
            "source": "instagram_live_webhook",
            "assistant_mode": assistant_mode,
            "delivery_status": delivery_status,
            "reply_meta": reply_meta,
            "delivery_meta": delivery_meta,
            "checkout_state": (
                next_checkout_draft.model_dump(mode="json")
                if next_checkout_draft is not None
                else None
            ),
        },
        sent_at=outbound_sent_at,
    )
    conversation.last_message_at = outbound_sent_at
    db.add(outbound_msg)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        outbound_msg.external_message_id = None
        db.add(outbound_msg)
        db.commit()

    logger.info(
        "Instagram live message processed store_id=%s conversation_id=%s assistant_mode=%s delivery_status=%s reply_utf8_bytes=%d",
        store.id,
        conversation.id,
        assistant_mode,
        delivery_status,
        reply_utf8_bytes,
    )

    return InstagramEventProcessingOutcome(
        status="replied" if delivery_status == "sent" else "send_failed",
        conversation_id=conversation.id,
        assistant_mode=assistant_mode,
        delivery_status=delivery_status,
        reply_utf8_bytes=reply_utf8_bytes,
    )


async def process_instagram_webhook_events(
    *,
    events: tuple[InstagramIncomingMessageEvent, ...],
    settings: InstagramSettings | None = None,
    session_factory: Callable[[], Session] | None = None,
    messaging_client: InstagramMessagingClient | None = None,
    provider_override: Any = None,
) -> list[InstagramEventProcessingOutcome]:
    """Background task entry point processing verified incoming Instagram DM events."""
    resolved_settings = settings or get_instagram_settings()
    if not resolved_settings.auto_reply_enabled or not events:
        return []

    if session_factory is None:
        from app.db import SessionLocal

        active_session_factory = SessionLocal
    else:
        active_session_factory = session_factory

    active_client = messaging_client or InstagramMessagingClient(
        settings=resolved_settings
    )

    outcomes: list[InstagramEventProcessingOutcome] = []
    with active_session_factory() as db:
        for event in events:
            try:
                outcome = await process_single_instagram_event(
                    db=db,
                    event=event,
                    settings=resolved_settings,
                    messaging_client=active_client,
                    provider_override=provider_override,
                )
                outcomes.append(outcome)
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                logger.error(
                    "Instagram live message processing failed unexpectedly error_type=%s",
                    type(exc).__name__,
                )
    return outcomes
