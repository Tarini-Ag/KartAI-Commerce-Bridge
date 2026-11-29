"""Shared commerce simulator logic reused by WhatsApp and Instagram channel routes."""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from fastapi import HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.api.v1.demo import resolve_configured_demo_store
from app.api.v1.deps import escape_like
from app.api.v1.storefront import execute_storefront_checkout
from app.models.channel import Channel
from app.models.conversation import Conversation
from app.models.customer import Customer
from app.models.inventory import Inventory
from app.models.message import Message
from app.models.order import Order
from app.models.product import Product
from app.models.store import Store
from app.schemas.storefront import (
    StorefrontCheckoutItemRequest,
    StorefrontCheckoutRequest,
)
from app.schemas.whatsapp_simulator import (
    SimulatorConversationDetailResponse,
    SimulatorConversationListResponse,
    SimulatorConversationSummary,
    SimulatorCustomerSummary,
    SimulatorMessageExchangeResponse,
    SimulatorMessageResponse,
)

SimulatorPlatform = Literal["whatsapp", "instagram"]

logger = logging.getLogger(__name__)

_MAX_PRICE_PATTERN = re.compile(
    r"(?:under|below|less\s+than|max(?:imum)?|up\s*to|<=?)\s*(?:rs\.?|inr|₹|\$)?\s*(\d+(?:\.\d{1,2})?)",
    re.IGNORECASE,
)
_MIN_PRICE_PATTERN = re.compile(
    r"(?:over|above|more\s+than|min(?:imum)?|>=?)\s*(?:rs\.?|inr|₹|\$)?\s*(\d+(?:\.\d{1,2})?)",
    re.IGNORECASE,
)
ORDER_NUMBER_PATTERN = re.compile(r"\b((?:CHK|ORD)-[A-Z0-9-]+)\b", re.IGNORECASE)
ORDER_TRACKING_INTENT_PATTERN = re.compile(
    r"(?:\bwhere(?:'s|\s+is)\s+my\s+order\b|\btrack\s+(?:my\s+)?order\b|"
    r"\b(?:what(?:'s|\s+is)\s+(?:my\s+)?|check\s+(?:my\s+)?|show\s+(?:my\s+)?)?order\s+status\b|"
    r"\bstatus\s+of\s+my\s+order\b|\bcheck\s+my\s+order\b|"
    r"\b(?:my\s+)?(?:latest|recent|last)\s+order\b)",
    re.IGNORECASE,
)
_FILLER_PHRASES = re.compile(
    r"\b(?:please|show\s+me|show|find\s+me|find|search\s+for|search|looking\s+for|look\s+for|"
    r"do\s+you\s+have|have\s+you\s+got|got\s+any|any|can\s+i\s+see|i\s+want|want|buy|"
    r"products|product|items|item|catalogue|catalog|store|all|everything|the|me|for|in|stock|with|price|priced|rs|inr)\b",
    re.IGNORECASE,
)

_PLATFORM_CHANNEL_CONFIG: dict[SimulatorPlatform, dict[str, str]] = {
    "whatsapp": {
        "label": "WhatsApp Simulator",
        "external_prefix": "whatsapp-sim",
        "display_name": "WhatsApp Simulator (Demo Mode)",
        "handle_or_phone": "demo-simulator",
        "not_found": "WhatsApp simulator conversation not found.",
    },
    "instagram": {
        "label": "Instagram DM Simulator",
        "external_prefix": "instagram-sim",
        "display_name": "Instagram DM Simulator (Demo Mode)",
        "handle_or_phone": "demo-instagram-simulator",
        "not_found": "Instagram DM simulator conversation not found.",
    },
}


def format_simulator_money(
    amount: Decimal | str | int | float,
    currency: str,
) -> str:
    """Format monetary totals naturally for buyer messaging."""
    quantized = Decimal(str(amount)).quantize(Decimal("0.01"))
    if quantized == quantized.to_integral():
        amount_text = f"{quantized:,.0f}"
    else:
        amount_text = f"{quantized:,.2f}"
    if currency.upper() == "INR":
        return f"₹{amount_text}"
    return f"{currency} {amount_text}"


def format_tracked_order_reply(tracked: Any) -> str:
    """Render a buyer-safe order status message strictly from real DB order fields."""
    items_summary = ", ".join(
        f"{item.product_name} × {item.quantity}" for item in tracked.items
    )
    total_text = format_simulator_money(tracked.total_amount, tracked.currency)
    lines = [
        "Here is the current status of your order:",
        "",
        f"Order ID: #{tracked.order_number}",
    ]
    if items_summary:
        lines.append(f"Item: {items_summary}")
    lines.extend(
        [
            f"Total: {total_text}",
            f"Status: {str(tracked.status).capitalize()}",
        ]
    )
    return "\n".join(lines)


def classify_simulator_failure_category(exc: BaseException) -> str:
    """Classify LLM/assistant exceptions for secret-free structured simulator logs."""
    from app.assistant.permissions import (
        AssistantConfigurationError,
        AssistantError,
        AssistantProviderError,
        AssistantProviderRateLimitError,
        AssistantProviderTimeoutError,
    )

    if isinstance(exc, (asyncio.TimeoutError, TimeoutError, AssistantProviderTimeoutError)):
        return "timeout"
    if isinstance(exc, AssistantProviderRateLimitError):
        return "rate_limit"
    if isinstance(exc, AssistantConfigurationError):
        return "configuration"
    if isinstance(exc, AssistantProviderError):
        return "provider_unavailable"
    if isinstance(exc, AssistantError):
        return "assistant_error"
    return "unexpected_error"


def resolve_simulator_provider(provider_override: Any) -> tuple[Any, float]:
    """Build bounded fail-fast simulator Gemini provider when Gemini is active."""
    from app.assistant.config import (
        get_selected_provider_name,
        get_simulator_gemini_settings,
        get_simulator_gemini_timeout_seconds,
    )
    from app.assistant.providers.gemini_provider import GeminiInteractionsProvider

    timeout_seconds = get_simulator_gemini_timeout_seconds()
    if provider_override is not None:
        return provider_override, timeout_seconds

    if get_selected_provider_name() == "gemini":
        sim_settings = get_simulator_gemini_settings()
        return GeminiInteractionsProvider(settings=sim_settings), sim_settings.timeout_seconds

    return None, timeout_seconds


def ensure_demo_store_match(
    db: Session,
    requested_store_id: uuid.UUID,
    *,
    platform: SimulatorPlatform,
) -> Store:
    demo_store = resolve_configured_demo_store(db)
    if requested_store_id != demo_store.id:
        label = _PLATFORM_CHANNEL_CONFIG[platform]["label"]
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"{label} access is restricted to the configured demo store.",
        )
    return demo_store


def simulator_channel_external_id(
    store_id: uuid.UUID,
    platform: SimulatorPlatform,
) -> str:
    prefix = _PLATFORM_CHANNEL_CONFIG[platform]["external_prefix"]
    return f"{prefix}-{store_id}"


def get_or_create_demo_channel(
    db: Session,
    store_id: uuid.UUID,
    platform: SimulatorPlatform,
) -> Channel:
    """Resolve or create the single demo simulator Channel row for a platform."""
    cfg = _PLATFORM_CHANNEL_CONFIG[platform]
    external_id = simulator_channel_external_id(store_id, platform)
    channel = db.scalar(
        select(Channel).where(
            Channel.provider == platform,
            Channel.external_account_id == external_id,
        )
    )
    if channel is not None:
        return channel

    channel = Channel(
        store_id=store_id,
        provider=platform,
        external_account_id=external_id,
        display_name=cfg["display_name"],
        handle_or_phone=cfg["handle_or_phone"],
        status="connected",
        metadata_json={"demo_mode": True, "simulator": True, "platform": platform},
    )
    db.add(channel)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(Channel).where(
                Channel.provider == platform,
                Channel.external_account_id == external_id,
            )
        )
        if existing is not None:
            return existing
        raise
    db.refresh(channel)
    return channel


def load_conversation_or_404(
    db: Session,
    *,
    store_id: uuid.UUID,
    conversation_id: uuid.UUID,
    platform: SimulatorPlatform,
) -> Conversation:
    """Load simulator conversation + customer + channel without pulling all messages."""
    external_id = simulator_channel_external_id(store_id, platform)
    conversation = db.scalar(
        select(Conversation)
        .join(Channel, Conversation.channel_id == Channel.id)
        .options(joinedload(Conversation.customer), joinedload(Conversation.channel))
        .where(
            Conversation.id == conversation_id,
            Conversation.store_id == store_id,
            Conversation.platform == platform,
            Channel.store_id == store_id,
            Channel.provider == platform,
            Channel.external_account_id == external_id,
        )
    )
    if conversation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=_PLATFORM_CHANNEL_CONFIG[platform]["not_found"],
        )
    return conversation


def truncate_preview(raw_body: str | None) -> str | None:
    if raw_body and len(raw_body) > 120:
        return f"{raw_body[:117]}..."
    return raw_body


def build_conversation_summary(
    conversation: Conversation,
    *,
    customer: Customer | None = None,
    last_message_preview: str | None = None,
) -> SimulatorConversationSummary:
    resolved_customer = customer if customer is not None else conversation.customer
    return SimulatorConversationSummary(
        id=conversation.id,
        store_id=conversation.store_id,
        channel_id=conversation.channel_id,
        customer=SimulatorCustomerSummary.model_validate(resolved_customer),
        status=conversation.status,
        last_message_at=conversation.last_message_at,
        last_message_preview=truncate_preview(last_message_preview),
        created_at=conversation.created_at,
    )


def fetch_latest_message_preview(
    db: Session,
    conversation_id: uuid.UUID,
) -> str | None:
    return db.scalar(
        select(Message.body)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.sent_at.desc(), Message.created_at.desc(), Message.id.desc())
        .limit(1)
    )


def fetch_ordered_conversation_messages(
    db: Session,
    conversation_id: uuid.UUID,
) -> list[Message]:
    return list(
        db.scalars(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.sent_at.asc(), Message.created_at.asc(), Message.id.asc())
        ).all()
    )


def list_platform_conversations(
    db: Session,
    *,
    demo_store: Store,
    platform: SimulatorPlatform,
) -> SimulatorConversationListResponse:
    """List persisted conversations for one simulator channel with latest previews."""
    channel = get_or_create_demo_channel(db, demo_store.id, platform)
    conversations = list(
        db.scalars(
            select(Conversation)
            .options(joinedload(Conversation.customer))
            .where(
                Conversation.store_id == demo_store.id,
                Conversation.channel_id == channel.id,
                Conversation.platform == platform,
            )
            .order_by(
                Conversation.last_message_at.desc().nullslast(),
                Conversation.created_at.desc(),
            )
        ).all()
    )

    latest_previews: dict[uuid.UUID, str | None] = {}
    if conversations:
        conv_ids = [conv.id for conv in conversations]
        preview_rows = db.execute(
            select(Message.conversation_id, Message.body)
            .where(Message.conversation_id.in_(conv_ids))
            .distinct(Message.conversation_id)
            .order_by(
                Message.conversation_id,
                Message.sent_at.desc(),
                Message.created_at.desc(),
                Message.id.desc(),
            )
        ).all()
        latest_previews = {cid: body for cid, body in preview_rows}

    return SimulatorConversationListResponse(
        store_id=demo_store.id,
        channel_id=channel.id,
        demo_mode=True,
        conversations=[
            build_conversation_summary(
                conv,
                last_message_preview=latest_previews.get(conv.id),
            )
            for conv in conversations
        ],
    )


def get_platform_conversation_detail(
    db: Session,
    *,
    demo_store: Store,
    conversation_id: uuid.UUID,
    platform: SimulatorPlatform,
) -> SimulatorConversationDetailResponse:
    """Fetch a single simulator conversation and its persisted message history."""
    conversation = load_conversation_or_404(
        db,
        store_id=demo_store.id,
        conversation_id=conversation_id,
        platform=platform,
    )
    ordered_messages = fetch_ordered_conversation_messages(db, conversation.id)
    last_preview = ordered_messages[-1].body if ordered_messages else None
    return SimulatorConversationDetailResponse(
        conversation=build_conversation_summary(
            conversation,
            last_message_preview=last_preview,
        ),
        messages=[
            SimulatorMessageResponse.model_validate(msg)
            for msg in ordered_messages
        ],
    )


def _parse_price_match(pattern: re.Pattern[str], text: str) -> tuple[Decimal | None, str]:
    match = pattern.search(text)
    if not match:
        return None, text
    try:
        value = Decimal(match.group(1)).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None, text
    stripped = f"{text[:match.start()]} {text[match.end():]}"
    return value, stripped


def extract_search_intent(
    message: str,
) -> tuple[str | None, Decimal | None, Decimal | None, bool]:
    max_price, remaining = _parse_price_match(_MAX_PRICE_PATTERN, message)
    min_price, remaining = _parse_price_match(_MIN_PRICE_PATTERN, remaining)

    cleaned = _FILLER_PHRASES.sub(" ", remaining)
    cleaned = re.sub(r"[^\w\s-]", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    explicit_browse = bool(
        max_price is not None
        or min_price is not None
        or re.search(
            r"\b(?:show|find|search|product|products|item|items|catalog|catalogue|browse|list|earring|kurta|buy|price)\b",
            message,
            re.IGNORECASE,
        )
    )
    return (cleaned or None), min_price, max_price, explicit_browse


def run_buyer_catalog_search(
    db: Session,
    *,
    store_id: uuid.UUID,
    customer_id: uuid.UUID,
    raw_message: str,
    verified_store: Store | None = None,
) -> list[dict[str, Any]]:
    """Run a single live DB product+inventory search matching buyer query & price filters."""
    from app.assistant.permissions import authorize_tool_call
    from app.assistant.schemas import AssistantContext, ProductSearchItem
    from app.assistant.tools import _derive_stock_status, _resolve_store

    buyer_ctx = AssistantContext(
        store_id=store_id,
        role="buyer",
        customer_id=customer_id,
    )
    authorize_tool_call(buyer_ctx, "search_products")
    _resolve_store(db, buyer_ctx, verified_store)

    query, min_price, max_price, _ = extract_search_intent(raw_message)
    if min_price is not None and max_price is not None and min_price > max_price:
        return []

    filters = [
        Product.store_id == store_id,
        Product.is_active.is_(True),
    ]
    if min_price is not None:
        filters.append(Product.price >= min_price)
    if max_price is not None:
        filters.append(Product.price <= max_price)

    multi_tokens: list[str] = []
    if query is not None:
        if " " in query:
            multi_tokens = [tok for tok in query.split() if len(tok) >= 3][:4]
        if len(multi_tokens) > 1:
            token_clauses = [
                or_(
                    Product.name.ilike(f"%{escape_like(tok)}%", escape="\\"),
                    Product.category.ilike(f"%{escape_like(tok)}%", escape="\\"),
                )
                for tok in multi_tokens
            ]
            filters.append(or_(*token_clauses))
            row_limit = 50
        else:
            escaped = escape_like(query)
            pattern = f"%{escaped}%"
            filters.append(
                or_(
                    Product.name.ilike(pattern, escape="\\"),
                    Product.category.ilike(pattern, escape="\\"),
                )
            )
            row_limit = 10
    else:
        row_limit = 10

    stmt = (
        select(Product, Inventory)
        .outerjoin(
            Inventory,
            (Inventory.product_id == Product.id)
            & (Inventory.store_id == Product.store_id),
        )
        .where(*filters)
        .order_by(Product.name.asc(), Product.id.asc())
        .limit(row_limit)
    )
    rows = db.execute(stmt).all()

    items: list[dict[str, Any]] = []
    for product, inventory in rows:
        avail = inventory.available_quantity if inventory is not None else None
        threshold = inventory.low_stock_threshold if inventory is not None else None
        serialized = ProductSearchItem(
            product_id=product.id,
            name=product.name,
            description=product.description,
            sku=product.sku,
            category=product.category,
            price=product.price,
            currency=product.currency,
            available_quantity=avail,
            stock_status=_derive_stock_status(avail, threshold),
        ).model_dump(mode="json")
        items.append(serialized)

    if len(multi_tokens) > 1 and items:
        lowered_tokens = [tok.lower() for tok in multi_tokens]
        all_match = [
            item
            for item in items
            if all(
                tok in f"{item['name']} {item.get('category') or ''}".lower()
                for tok in lowered_tokens
            )
        ]
        selected = all_match if all_match else items
        return selected[:10]

    return items


async def execute_simulator_message_turn(
    *,
    db: Session,
    demo_store: Store,
    conversation: Conversation,
    platform: SimulatorPlatform,
    message_text: str,
    provider_override: Any,
    route_logger: logging.Logger | None = None,
) -> SimulatorMessageExchangeResponse:
    """Process one buyer message with bounded LLM + deterministic DB fallback."""
    active_logger = route_logger or logger
    from app.assistant.permissions import AssistantError
    from app.assistant.schemas import AssistantContext, TrackOrderInput
    from app.assistant.service import (
        MAX_HISTORY_MESSAGES,
        ConversationMessage,
        run_assistant_turn,
    )
    from app.assistant.tools import track_order

    resolved_store_id = demo_store.id
    history_rows = db.execute(
        select(Message.direction, Message.body)
        .where(
            Message.conversation_id == conversation.id,
            Message.body.is_not(None),
        )
        .order_by(Message.sent_at.desc(), Message.created_at.desc(), Message.id.desc())
        .limit(MAX_HISTORY_MESSAGES)
    ).all()
    prior_history = [
        ConversationMessage(
            role="user" if direction == "inbound" else "assistant",
            content=body,
        )
        for direction, body in reversed(history_rows)
        if body and body.strip()
    ]

    inbound_time = datetime.now(timezone.utc)
    inbound_msg = Message(
        store_id=resolved_store_id,
        conversation_id=conversation.id,
        platform=platform,
        direction="inbound",
        sender_type="customer",
        message_type="text",
        body=message_text,
        payload_json={"demo_mode": True, "platform": platform},
        sent_at=inbound_time,
    )

    buyer_ctx = AssistantContext(
        store_id=resolved_store_id,
        role="buyer",
        customer_id=conversation.customer_id,
    )

    outbound_body: str
    outbound_payload: dict[str, Any] = {"demo_mode": True, "platform": platform}
    llm_started = time.perf_counter()
    timeout_seconds = 5.0

    try:
        active_provider, timeout_seconds = resolve_simulator_provider(provider_override)
        llm_result = await asyncio.wait_for(
            run_assistant_turn(
                db=db,
                context=buyer_ctx,
                user_message=message_text,
                history=prior_history,
                provider=active_provider,
            ),
            timeout=timeout_seconds,
        )
        provider_latency_ms = int(round((time.perf_counter() - llm_started) * 1000))
        active_logger.info(
            "%s assistant succeeded provider=%s model=%s iterations=%d provider_latency_ms=%d",
            _PLATFORM_CHANNEL_CONFIG[platform]["label"],
            llm_result.provider,
            llm_result.model,
            llm_result.iterations,
            provider_latency_ms,
            extra={
                "platform": platform,
                "provider": llm_result.provider,
                "model": llm_result.model,
                "iterations": llm_result.iterations,
                "provider_latency_ms": provider_latency_ms,
            },
        )
        outbound_body = llm_result.message
        outbound_payload["assistant_mode"] = "llm"
        outbound_payload["provider"] = llm_result.provider
        outbound_payload["model"] = llm_result.model
        outbound_payload["tool_calls"] = [
            trace.model_dump() for trace in llm_result.tool_calls
        ]

        if any(
            trace.tool_name == "search_products" and trace.status == "executed"
            for trace in llm_result.tool_calls
        ):
            cards = run_buyer_catalog_search(
                db,
                store_id=resolved_store_id,
                customer_id=conversation.customer_id,
                raw_message=message_text,
                verified_store=demo_store,
            )
            if cards:
                outbound_payload["products"] = cards
    except Exception as exc:  # noqa: BLE001
        if isinstance(exc, HTTPException):
            raise
        provider_latency_ms = int(round((time.perf_counter() - llm_started) * 1000))
        failure_category = classify_simulator_failure_category(exc)
        fallback_started = time.perf_counter()

        order_match = ORDER_NUMBER_PATTERN.search(message_text)
        _, min_price, max_price, explicit_browse = extract_search_intent(message_text)

        if order_match:
            order_number = order_match.group(1).upper()
            try:
                tracked = track_order(
                    db,
                    buyer_ctx,
                    TrackOrderInput(order_number=order_number),
                    verified_store=demo_store,
                )
                outbound_body = format_tracked_order_reply(tracked)
                outbound_payload["assistant_mode"] = "tool_fallback"
                outbound_payload["tracked_order"] = tracked.model_dump(mode="json")
            except AssistantError:
                outbound_body = (
                    f"No order matching '#{order_number}' was found for your account."
                )
                outbound_payload["assistant_mode"] = "tool_fallback"
        elif ORDER_TRACKING_INTENT_PATTERN.search(message_text):
            latest_order_number = db.scalar(
                select(Order.order_number)
                .where(
                    Order.store_id == resolved_store_id,
                    Order.customer_id == conversation.customer_id,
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
                    verified_store=demo_store,
                )
                outbound_body = format_tracked_order_reply(tracked)
                outbound_payload["assistant_mode"] = "tool_fallback"
                outbound_payload["tracked_order"] = tracked.model_dump(mode="json")
            else:
                outbound_body = (
                    "You haven't placed an order with us yet. "
                    "Tell me what you're looking for and I'll help you browse our catalogue!"
                )
                outbound_payload["assistant_mode"] = "tool_fallback"
        else:
            cards = run_buyer_catalog_search(
                db,
                store_id=resolved_store_id,
                customer_id=conversation.customer_id,
                raw_message=message_text,
                verified_store=demo_store,
            )
            if cards:
                price_note = f" under {max_price}" if max_price is not None else ""
                outbound_body = (
                    f"Found {len(cards)} active product(s){price_note} in our catalogue. "
                    "Select a product and quantity below to check stock and order:"
                )
                outbound_payload["assistant_mode"] = "tool_fallback"
                outbound_payload["products"] = cards
            elif explicit_browse or min_price is not None or max_price is not None:
                outbound_body = (
                    "No active products matched your search. "
                    "Try a broader keyword or ask \"Show me all products\"."
                )
                outbound_payload["assistant_mode"] = "tool_fallback"
            else:
                outbound_body = (
                    "Hi! I can help you browse products (e.g. \"Show me silver earrings under 500\"), "
                    "check live stock, place an order, or check your order status (e.g. \"Where is my order?\")."
                )
                outbound_payload["assistant_mode"] = "provider_unavailable"

        fallback_latency_ms = int(round((time.perf_counter() - fallback_started) * 1000))
        active_logger.warning(
            "%s fallback executed failure_category=%s error_type=%s provider_latency_ms=%d fallback_latency_ms=%d timeout_seconds=%.2f assistant_mode=%s",
            _PLATFORM_CHANNEL_CONFIG[platform]["label"],
            failure_category,
            type(exc).__name__,
            provider_latency_ms,
            fallback_latency_ms,
            timeout_seconds,
            outbound_payload.get("assistant_mode", "unknown"),
            extra={
                "platform": platform,
                "failure_category": failure_category,
                "error_type": type(exc).__name__,
                "provider_latency_ms": provider_latency_ms,
                "fallback_latency_ms": fallback_latency_ms,
                "timeout_seconds": timeout_seconds,
                "assistant_mode": outbound_payload.get("assistant_mode", "unknown"),
            },
        )

    outbound_time = datetime.now(timezone.utc)
    if outbound_time <= inbound_time:
        outbound_time = inbound_time + timedelta(microseconds=1)
    outbound_msg = Message(
        store_id=resolved_store_id,
        conversation_id=conversation.id,
        platform=platform,
        direction="outbound",
        sender_type="ai",
        message_type="interactive" if "products" in outbound_payload else "text",
        body=outbound_body,
        payload_json=outbound_payload,
        sent_at=outbound_time,
    )
    conversation.last_message_at = outbound_time
    db.add_all([inbound_msg, outbound_msg])
    db.commit()

    return SimulatorMessageExchangeResponse(
        conversation=build_conversation_summary(
            conversation,
            customer=conversation.customer,
            last_message_preview=outbound_msg.body,
        ),
        appended_messages=[
            SimulatorMessageResponse.model_validate(inbound_msg),
            SimulatorMessageResponse.model_validate(outbound_msg),
        ],
    )


def execute_simulator_stock_check(
    *,
    db: Session,
    demo_store: Store,
    conversation: Conversation,
    platform: SimulatorPlatform,
    product_id: uuid.UUID,
    quantity: int,
) -> SimulatorMessageExchangeResponse:
    """Check real DB stock for a buyer-selected product + quantity and persist the exchange."""
    from app.assistant.permissions import AssistantNotFoundError
    from app.assistant.schemas import AssistantContext, CheckStockInput
    from app.assistant.tools import check_stock_with_product

    resolved_store_id = demo_store.id
    buyer_ctx = AssistantContext(
        store_id=resolved_store_id,
        role="buyer",
        customer_id=conversation.customer_id,
    )
    try:
        product, stock = check_stock_with_product(
            db,
            buyer_ctx,
            CheckStockInput(product_id=product_id),
            verified_store=demo_store,
        )
    except AssistantNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

    available = stock.available_quantity or 0
    can_order = stock.is_active and stock.available_quantity is not None and available >= quantity

    inbound_time = datetime.now(timezone.utc)
    inbound_msg = Message(
        store_id=resolved_store_id,
        conversation_id=conversation.id,
        platform=platform,
        direction="inbound",
        sender_type="customer",
        message_type="interactive",
        body=f"Check stock for {stock.product_name} × {quantity}",
        payload_json={
            "demo_mode": True,
            "platform": platform,
            "action": "select_product",
            "product_id": str(stock.product_id),
            "quantity": quantity,
        },
        sent_at=inbound_time,
    )

    if not stock.is_active:
        reply = f"{stock.product_name} is currently unavailable in this store."
    elif stock.available_quantity is None:
        reply = f"{stock.product_name} does not have an active stock record yet."
    elif available < quantity:
        reply = (
            f"Only {available} unit(s) of {stock.product_name} are currently in stock "
            f"(you requested {quantity}). Please choose a lower quantity."
        )
    else:
        line_total = (product.price * quantity).quantize(Decimal("0.01"))
        reply = (
            f"{stock.product_name} is in stock ({available} available). "
            f"{quantity} × {product.price} {product.currency} = {line_total} {product.currency}. "
            "Enter your delivery details below to confirm your order."
        )

    outbound_time = datetime.now(timezone.utc)
    if outbound_time <= inbound_time:
        outbound_time = inbound_time + timedelta(microseconds=1)
    outbound_msg = Message(
        store_id=resolved_store_id,
        conversation_id=conversation.id,
        platform=platform,
        direction="outbound",
        sender_type="ai",
        message_type="interactive",
        body=reply,
        payload_json={
            "demo_mode": True,
            "platform": platform,
            "action": "stock_check",
            "product_id": str(stock.product_id),
            "product_name": stock.product_name,
            "sku": stock.sku,
            "unit_price": str(product.price),
            "currency": product.currency,
            "quantity": quantity,
            "available_quantity": stock.available_quantity,
            "stock_status": stock.stock_status,
            "is_active": stock.is_active,
            "can_order": can_order,
        },
        sent_at=outbound_time,
    )
    conversation.last_message_at = outbound_time
    db.add_all([inbound_msg, outbound_msg])
    db.commit()

    return SimulatorMessageExchangeResponse(
        conversation=build_conversation_summary(
            conversation,
            customer=conversation.customer,
            last_message_preview=outbound_msg.body,
        ),
        appended_messages=[
            SimulatorMessageResponse.model_validate(inbound_msg),
            SimulatorMessageResponse.model_validate(outbound_msg),
        ],
    )


def execute_simulator_confirm_order(
    *,
    db: Session,
    demo_store: Store,
    conversation: Conversation,
    platform: SimulatorPlatform,
    checkout_token: uuid.UUID,
    product_id: uuid.UUID,
    quantity: int,
    delivery_address: str,
    contact_phone: str | None = None,
) -> tuple[SimulatorMessageExchangeResponse, bool]:
    """Place an idempotent order through execute_storefront_checkout and persist confirmation."""
    resolved_store_id = demo_store.id
    customer = conversation.customer

    resolved_phone = customer.phone
    if contact_phone is not None:
        if resolved_phone is not None:
            if resolved_phone != contact_phone:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="This customer already has a verified phone number on file.",
                )
        else:
            existing_phone_owner = db.scalar(
                select(Customer.id).where(
                    Customer.store_id == resolved_store_id,
                    Customer.phone == contact_phone,
                    Customer.id != customer.id,
                )
            )
            if existing_phone_owner is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="A customer with this phone number already exists in this store.",
                )
            customer.phone = contact_phone
            db.flush()
            resolved_phone = contact_phone

    if not resolved_phone:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide a valid phone number before confirming the order.",
        )

    default_buyer_name = (
        f"@{customer.instagram_id}"
        if platform == "instagram" and customer.instagram_id
        else "WhatsApp Buyer"
    )
    checkout_request = StorefrontCheckoutRequest(
        checkout_token=checkout_token,
        name=customer.name or default_buyer_name,
        phone=resolved_phone,
        email=customer.email,
        delivery_address=delivery_address,
        items=[
            StorefrontCheckoutItemRequest(
                product_id=product_id,
                quantity=quantity,
            )
        ],
    )

    order_result, created_new = execute_storefront_checkout(
        db,
        store_id=resolved_store_id,
        payload=checkout_request,
        channel_id=conversation.channel_id,
        conversation_id=conversation.id,
        verified_store=demo_store,
        verified_customer=customer,
        verified_channel=conversation.channel,
        verified_conversation=conversation,
    )

    if not created_new:
        latest_preview = fetch_latest_message_preview(db, conversation.id)
        return (
            SimulatorMessageExchangeResponse(
                conversation=build_conversation_summary(
                    conversation,
                    customer=customer,
                    last_message_preview=latest_preview,
                ),
                appended_messages=[],
                order=order_result,
                created_new_order=False,
            ),
            False,
        )

    inbound_time = datetime.now(timezone.utc)
    inbound_msg = Message(
        store_id=resolved_store_id,
        conversation_id=conversation.id,
        platform=platform,
        direction="inbound",
        sender_type="customer",
        message_type="text",
        body=f"Confirm order × {quantity} · Deliver to: {delivery_address}",
        payload_json={
            "demo_mode": True,
            "platform": platform,
            "action": "confirm_order",
            "product_id": str(product_id),
            "quantity": quantity,
        },
        sent_at=inbound_time,
    )

    outbound_time = datetime.now(timezone.utc)
    if outbound_time <= inbound_time:
        outbound_time = inbound_time + timedelta(microseconds=1)
    items_summary = ", ".join(
        f"{item.product_name} × {item.quantity}" for item in order_result.items
    )
    total_text = format_simulator_money(
        order_result.total_amount, order_result.currency
    )
    follow_up = (
        "Thank you for shopping with us! You can DM us anytime to check your order status."
        if platform == "instagram"
        else "Thank you for shopping with us! You can message us anytime to check your order status."
    )
    confirmation_body = "\n".join(
        [
            "Your order has been placed successfully!",
            "",
            f"Order ID: #{order_result.order_number}",
            f"Item: {items_summary}",
            f"Total: {total_text}",
            f"Delivery Address: {delivery_address}",
            f"Status: {str(order_result.status).capitalize()}",
            "",
            follow_up,
        ]
    )
    outbound_msg = Message(
        store_id=resolved_store_id,
        conversation_id=conversation.id,
        platform=platform,
        direction="outbound",
        sender_type="ai",
        message_type="interactive",
        body=confirmation_body,
        payload_json={
            "demo_mode": True,
            "platform": platform,
            "action": "order_confirmed",
            "delivery_address": delivery_address,
            "order": order_result.model_dump(mode="json"),
        },
        sent_at=outbound_time,
    )
    conversation.last_message_at = outbound_time
    db.add_all([inbound_msg, outbound_msg])
    db.commit()

    return (
        SimulatorMessageExchangeResponse(
            conversation=build_conversation_summary(
                conversation,
                customer=customer,
                last_message_preview=outbound_msg.body,
            ),
            appended_messages=[
                SimulatorMessageResponse.model_validate(inbound_msg),
                SimulatorMessageResponse.model_validate(outbound_msg),
            ],
            order=order_result,
            created_new_order=True,
        ),
        True,
    )
