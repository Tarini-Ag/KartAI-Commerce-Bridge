"""WhatsApp Simulator (Demo Mode) API routes (v1) reusing buyer tools and storefront checkout."""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.api.v1.demo import resolve_configured_demo_store
from app.api.v1.storefront import execute_storefront_checkout
from app.db import get_db
from app.models.channel import Channel
from app.models.conversation import Conversation
from app.models.customer import Customer
from app.models.message import Message
from app.models.product import Product
from app.schemas.storefront import (
    StorefrontCheckoutItemRequest,
    StorefrontCheckoutRequest,
)
from app.schemas.whatsapp_simulator import (
    SimulatorCheckStockRequest,
    SimulatorConfirmOrderRequest,
    SimulatorConversationDetailResponse,
    SimulatorConversationListResponse,
    SimulatorConversationSummary,
    SimulatorCustomerSummary,
    SimulatorMessageExchangeResponse,
    SimulatorMessageResponse,
    SimulatorSendMessageRequest,
    SimulatorStartConversationRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/simulator/whatsapp", tags=["whatsapp-simulator"])

_MAX_PRICE_PATTERN = re.compile(
    r"(?:under|below|less\s+than|max(?:imum)?|up\s*to|<=?)\s*(?:rs\.?|inr|₹|\$)?\s*(\d+(?:\.\d{1,2})?)",
    re.IGNORECASE,
)
_MIN_PRICE_PATTERN = re.compile(
    r"(?:over|above|more\s+than|min(?:imum)?|>=?)\s*(?:rs\.?|inr|₹|\$)?\s*(\d+(?:\.\d{1,2})?)",
    re.IGNORECASE,
)
_ORDER_NUMBER_PATTERN = re.compile(r"\b((?:CHK|ORD)-[A-Z0-9-]+)\b", re.IGNORECASE)
_FILLER_PHRASES = re.compile(
    r"\b(?:please|show\s+me|show|find\s+me|find|search\s+for|search|looking\s+for|look\s+for|"
    r"do\s+you\s+have|have\s+you\s+got|got\s+any|any|can\s+i\s+see|i\s+want|want|buy|"
    r"products|product|items|item|catalogue|catalog|store|all|everything|the|me|for|in|stock|with|price|priced|rs|inr)\b",
    re.IGNORECASE,
)


def get_simulator_assistant_provider_override() -> Any:
    """Hook allowing tests to inject a deterministic mock AssistantProvider."""
    return None


def _classify_simulator_failure_category(exc: BaseException) -> str:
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


def _resolve_simulator_provider(provider_override: Any) -> tuple[Any, float]:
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


def _ensure_demo_store_match(db: Session, requested_store_id: uuid.UUID) -> uuid.UUID:
    demo_store = resolve_configured_demo_store(db)
    if requested_store_id != demo_store.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="WhatsApp Simulator access is restricted to the configured demo store.",
        )
    return demo_store.id


def _get_or_create_demo_whatsapp_channel(db: Session, store_id: uuid.UUID) -> Channel:
    external_id = f"whatsapp-sim-{store_id}"
    channel = db.scalar(
        select(Channel).where(
            Channel.provider == "whatsapp",
            Channel.external_account_id == external_id,
        )
    )
    if channel is not None:
        return channel

    channel = Channel(
        store_id=store_id,
        provider="whatsapp",
        external_account_id=external_id,
        display_name="WhatsApp Simulator (Demo Mode)",
        handle_or_phone="demo-simulator",
        status="connected",
        metadata_json={"demo_mode": True, "simulator": True},
    )
    db.add(channel)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(Channel).where(
                Channel.provider == "whatsapp",
                Channel.external_account_id == external_id,
            )
        )
        if existing is not None:
            return existing
        raise
    db.refresh(channel)
    return channel


def _upsert_simulator_customer(
    db: Session,
    *,
    store_id: uuid.UUID,
    name: str,
    phone: str,
) -> Customer:
    """Find or create a store customer by normalized phone, setting whatsapp_id safely."""
    wa_digits = phone.lstrip("+")
    customer = db.scalar(
        select(Customer).where(
            Customer.store_id == store_id,
            Customer.phone == phone,
        )
    )
    if customer is None and wa_digits:
        customer = db.scalar(
            select(Customer).where(
                Customer.store_id == store_id,
                Customer.whatsapp_id == wa_digits,
            )
        )

    if customer is not None:
        customer.name = name
        if customer.phone is None:
            customer.phone = phone
        if customer.whatsapp_id is None and wa_digits:
            taken = db.scalar(
                select(Customer.id).where(
                    Customer.store_id == store_id,
                    Customer.whatsapp_id == wa_digits,
                    Customer.id != customer.id,
                )
            )
            if taken is None:
                customer.whatsapp_id = wa_digits
        merged_meta = dict(customer.metadata_json or {})
        merged_meta.setdefault("source", "whatsapp_simulator_demo")
        customer.metadata_json = merged_meta
        db.flush()
        return customer

    wa_id_to_use: str | None = wa_digits or None
    if wa_id_to_use is not None:
        taken = db.scalar(
            select(Customer.id).where(
                Customer.store_id == store_id,
                Customer.whatsapp_id == wa_id_to_use,
            )
        )
        if taken is not None:
            wa_id_to_use = None

    customer = Customer(
        store_id=store_id,
        name=name,
        phone=phone,
        whatsapp_id=wa_id_to_use,
        metadata_json={"source": "whatsapp_simulator_demo"},
    )
    db.add(customer)
    db.flush()
    return customer


def _load_conversation_or_404(
    db: Session,
    *,
    store_id: uuid.UUID,
    channel_id: uuid.UUID,
    conversation_id: uuid.UUID,
) -> Conversation:
    conversation = db.scalar(
        select(Conversation)
        .options(selectinload(Conversation.customer), selectinload(Conversation.messages))
        .where(
            Conversation.id == conversation_id,
            Conversation.store_id == store_id,
            Conversation.channel_id == channel_id,
        )
    )
    if conversation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="WhatsApp simulator conversation not found.",
        )
    return conversation


def _sorted_messages(conversation: Conversation) -> list[Message]:
    return sorted(
        conversation.messages,
        key=lambda m: (m.sent_at, m.created_at, str(m.id)),
    )


def _to_conversation_summary(conversation: Conversation) -> SimulatorConversationSummary:
    ordered = _sorted_messages(conversation)
    last_preview = ordered[-1].body if ordered else None
    if last_preview and len(last_preview) > 120:
        last_preview = f"{last_preview[:117]}..."

    return SimulatorConversationSummary(
        id=conversation.id,
        store_id=conversation.store_id,
        channel_id=conversation.channel_id,
        customer=SimulatorCustomerSummary.model_validate(conversation.customer),
        status=conversation.status,
        last_message_at=conversation.last_message_at,
        last_message_preview=last_preview,
        created_at=conversation.created_at,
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


def _extract_search_intent(message: str) -> tuple[str | None, Decimal | None, Decimal | None, bool]:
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


def _run_buyer_catalog_search(
    db: Session,
    *,
    store_id: uuid.UUID,
    customer_id: uuid.UUID,
    raw_message: str,
) -> list[dict[str, Any]]:
    """Run existing buyer search_products tool to retrieve matching live product cards."""
    from app.assistant.schemas import AssistantContext, SearchProductsInput
    from app.assistant.tools import search_products

    buyer_ctx = AssistantContext(
        store_id=store_id,
        role="buyer",
        customer_id=customer_id,
    )
    query, min_price, max_price, _ = _extract_search_intent(raw_message)
    if min_price is not None and max_price is not None and min_price > max_price:
        return []

    first_res = search_products(
        db,
        buyer_ctx,
        SearchProductsInput(
            query=query,
            min_price=min_price,
            max_price=max_price,
            limit=10,
        ),
    )
    if first_res.items:
        return [item.model_dump(mode="json") for item in first_res.items]

    # Multi-word phrases like "silver earrings" may not match a contiguous substring
    # such as "Oxidized Silver Drop Earrings"; re-query per token via the same tool.
    if query and " " in query:
        tokens = [tok for tok in query.split() if len(tok) >= 3]
        if len(tokens) > 1:
            token_hits: list[dict[str, Any]] = []
            seen_ids: set[str] = set()
            for tok in tokens[:4]:
                res = search_products(
                    db,
                    buyer_ctx,
                    SearchProductsInput(
                        query=tok,
                        min_price=min_price,
                        max_price=max_price,
                        limit=10,
                    ),
                )
                for item in res.items:
                    pid = str(item.product_id)
                    if pid not in seen_ids:
                        seen_ids.add(pid)
                        token_hits.append(item.model_dump(mode="json"))

            if token_hits:
                all_match = [
                    item
                    for item in token_hits
                    if all(
                        tok.lower()
                        in f"{item['name']} {item.get('category') or ''}".lower()
                        for tok in tokens
                    )
                ]
                return all_match if all_match else token_hits

    return []


@router.get(
    "/conversations",
    response_model=SimulatorConversationListResponse,
)
def list_simulator_conversations(
    store_id: uuid.UUID = Query(..., description="Configured demo store UUID."),
    db: Session = Depends(get_db),
) -> SimulatorConversationListResponse:
    """List persisted WhatsApp simulator conversations for the configured demo store."""
    resolved_store_id = _ensure_demo_store_match(db, store_id)
    channel = _get_or_create_demo_whatsapp_channel(db, resolved_store_id)

    conversations = list(
        db.scalars(
            select(Conversation)
            .options(selectinload(Conversation.customer), selectinload(Conversation.messages))
            .where(
                Conversation.store_id == resolved_store_id,
                Conversation.channel_id == channel.id,
            )
            .order_by(
                Conversation.last_message_at.desc().nullslast(),
                Conversation.created_at.desc(),
            )
        ).all()
    )

    return SimulatorConversationListResponse(
        store_id=resolved_store_id,
        channel_id=channel.id,
        demo_mode=True,
        conversations=[_to_conversation_summary(conv) for conv in conversations],
    )


@router.post(
    "/conversations",
    response_model=SimulatorConversationDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
def start_simulator_conversation(
    payload: SimulatorStartConversationRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> SimulatorConversationDetailResponse:
    """Create or resume a persisted WhatsApp simulator thread for a buyer."""
    resolved_store_id = _ensure_demo_store_match(db, payload.store_id)
    demo_store = resolve_configured_demo_store(db)
    channel = _get_or_create_demo_whatsapp_channel(db, resolved_store_id)

    customer = _upsert_simulator_customer(
        db,
        store_id=resolved_store_id,
        name=payload.name,
        phone=payload.phone,
    )

    existing = db.scalar(
        select(Conversation)
        .options(selectinload(Conversation.customer), selectinload(Conversation.messages))
        .where(
            Conversation.store_id == resolved_store_id,
            Conversation.channel_id == channel.id,
            Conversation.customer_id == customer.id,
            Conversation.status == "open",
        )
        .order_by(Conversation.created_at.desc())
    )
    if existing is not None:
        db.commit()
        db.refresh(existing)
        response.status_code = status.HTTP_200_OK
        loaded = _load_conversation_or_404(
            db,
            store_id=resolved_store_id,
            channel_id=channel.id,
            conversation_id=existing.id,
        )
        return SimulatorConversationDetailResponse(
            conversation=_to_conversation_summary(loaded),
            messages=[
                SimulatorMessageResponse.model_validate(msg)
                for msg in _sorted_messages(loaded)
            ],
        )

    now = datetime.now(timezone.utc)
    conversation = Conversation(
        store_id=resolved_store_id,
        channel_id=channel.id,
        customer_id=customer.id,
        platform="whatsapp",
        external_thread_id=f"sim:{customer.phone or customer.id}",
        status="open",
        last_message_at=now,
    )
    db.add(conversation)
    db.flush()

    welcome = Message(
        store_id=resolved_store_id,
        conversation_id=conversation.id,
        platform="whatsapp",
        direction="outbound",
        sender_type="ai",
        message_type="text",
        body=(
            f"Welcome to {demo_store.name} (WhatsApp Simulator — Demo Mode). "
            "Ask me to find products (for example: \"Show me silver earrings under 500\"), "
            "check live stock, or place an order."
        ),
        payload_json={"demo_mode": True, "action": "welcome"},
        sent_at=now,
    )
    db.add(welcome)
    db.commit()

    loaded = _load_conversation_or_404(
        db,
        store_id=resolved_store_id,
        channel_id=channel.id,
        conversation_id=conversation.id,
    )
    return SimulatorConversationDetailResponse(
        conversation=_to_conversation_summary(loaded),
        messages=[
            SimulatorMessageResponse.model_validate(msg)
            for msg in _sorted_messages(loaded)
        ],
    )


@router.get(
    "/conversations/{conversation_id}",
    response_model=SimulatorConversationDetailResponse,
)
def get_simulator_conversation(
    conversation_id: uuid.UUID,
    store_id: uuid.UUID = Query(..., description="Configured demo store UUID."),
    db: Session = Depends(get_db),
) -> SimulatorConversationDetailResponse:
    """Retrieve a WhatsApp simulator conversation and its persisted messages."""
    resolved_store_id = _ensure_demo_store_match(db, store_id)
    channel = _get_or_create_demo_whatsapp_channel(db, resolved_store_id)
    conversation = _load_conversation_or_404(
        db,
        store_id=resolved_store_id,
        channel_id=channel.id,
        conversation_id=conversation_id,
    )
    return SimulatorConversationDetailResponse(
        conversation=_to_conversation_summary(conversation),
        messages=[
            SimulatorMessageResponse.model_validate(msg)
            for msg in _sorted_messages(conversation)
        ],
    )


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=SimulatorMessageExchangeResponse,
)
async def send_simulator_message(
    conversation_id: uuid.UUID,
    payload: SimulatorSendMessageRequest,
    db: Session = Depends(get_db),
    provider_override: Any = Depends(get_simulator_assistant_provider_override),
) -> SimulatorMessageExchangeResponse:
    """Persist a buyer message and respond using the buyer assistant engine and real DB tools."""
    from app.assistant.permissions import AssistantError
    from app.assistant.schemas import (
        AssistantContext,
        TrackOrderInput,
    )
    from app.assistant.service import (
        MAX_HISTORY_MESSAGES,
        ConversationMessage,
        run_assistant_turn,
    )
    from app.assistant.tools import track_order

    resolved_store_id = _ensure_demo_store_match(db, payload.store_id)
    channel = _get_or_create_demo_whatsapp_channel(db, resolved_store_id)
    conversation = _load_conversation_or_404(
        db,
        store_id=resolved_store_id,
        channel_id=channel.id,
        conversation_id=conversation_id,
    )

    prior_history = [
        ConversationMessage(
            role="user" if msg.direction == "inbound" else "assistant",
            content=msg.body,
        )
        for msg in _sorted_messages(conversation)
        if msg.body and msg.body.strip()
    ][-MAX_HISTORY_MESSAGES:]

    inbound_time = datetime.now(timezone.utc)
    inbound_msg = Message(
        store_id=resolved_store_id,
        conversation_id=conversation.id,
        platform="whatsapp",
        direction="inbound",
        sender_type="customer",
        message_type="text",
        body=payload.message,
        payload_json={"demo_mode": True},
        sent_at=inbound_time,
    )
    conversation.last_message_at = inbound_time
    db.add(inbound_msg)
    db.flush()

    buyer_ctx = AssistantContext(
        store_id=resolved_store_id,
        role="buyer",
        customer_id=conversation.customer_id,
    )

    outbound_body: str
    outbound_payload: dict[str, Any] = {"demo_mode": True}
    llm_started = time.perf_counter()
    timeout_seconds = 5.0

    try:
        active_provider, timeout_seconds = _resolve_simulator_provider(provider_override)
        llm_result = await asyncio.wait_for(
            run_assistant_turn(
                db=db,
                context=buyer_ctx,
                user_message=payload.message,
                history=prior_history,
                provider=active_provider,
            ),
            timeout=timeout_seconds,
        )
        provider_latency_ms = int(round((time.perf_counter() - llm_started) * 1000))
        logger.info(
            "WhatsApp simulator assistant succeeded provider=%s model=%s iterations=%d provider_latency_ms=%d",
            llm_result.provider,
            llm_result.model,
            llm_result.iterations,
            provider_latency_ms,
            extra={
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
            cards = _run_buyer_catalog_search(
                db,
                store_id=resolved_store_id,
                customer_id=conversation.customer_id,
                raw_message=payload.message,
            )
            if cards:
                outbound_payload["products"] = cards
    except Exception as exc:  # noqa: BLE001
        if isinstance(exc, HTTPException):
            raise
        provider_latency_ms = int(round((time.perf_counter() - llm_started) * 1000))
        failure_category = _classify_simulator_failure_category(exc)
        fallback_started = time.perf_counter()

        order_match = _ORDER_NUMBER_PATTERN.search(payload.message)
        _, min_price, max_price, explicit_browse = _extract_search_intent(
            payload.message
        )

        if order_match:
            order_number = order_match.group(1).upper()
            try:
                tracked = track_order(
                    db,
                    buyer_ctx,
                    TrackOrderInput(order_number=order_number),
                )
                outbound_body = (
                    f"Order {tracked.order_number} is currently {tracked.status.upper()} "
                    f"(Total: {tracked.total_amount} {tracked.currency}, {len(tracked.items)} item(s))."
                )
                outbound_payload["assistant_mode"] = "tool_fallback"
                outbound_payload["tracked_order"] = tracked.model_dump(mode="json")
            except AssistantError:
                outbound_body = (
                    f"No order matching '{order_number}' was found for this customer in the store."
                )
                outbound_payload["assistant_mode"] = "tool_fallback"
        else:
            cards = _run_buyer_catalog_search(
                db,
                store_id=resolved_store_id,
                customer_id=conversation.customer_id,
                raw_message=payload.message,
            )
            if cards:
                price_note = (
                    f" under {max_price}" if max_price is not None else ""
                )
                outbound_body = (
                    f"Found {len(cards)} active product(s){price_note} in the live store catalogue. "
                    "Select a product and quantity below to check stock and order:"
                )
                outbound_payload["assistant_mode"] = "tool_fallback"
                outbound_payload["products"] = cards
            elif explicit_browse or min_price is not None or max_price is not None:
                outbound_body = (
                    "No active products matched your search in the live store catalogue. "
                    "Try a broader keyword or ask \"Show me all products\"."
                )
                outbound_payload["assistant_mode"] = "tool_fallback"
            else:
                outbound_body = (
                    "The live AI chat model is currently unavailable. "
                    "You can still search live products directly (e.g. \"Show me silver earrings under 500\"), "
                    "check stock, or track an existing CHK-/ORD- order number."
                )
                outbound_payload["assistant_mode"] = "provider_unavailable"

        fallback_latency_ms = int(round((time.perf_counter() - fallback_started) * 1000))
        logger.warning(
            "WhatsApp simulator fallback executed failure_category=%s error_type=%s provider_latency_ms=%d fallback_latency_ms=%d timeout_seconds=%.2f assistant_mode=%s",
            failure_category,
            type(exc).__name__,
            provider_latency_ms,
            fallback_latency_ms,
            timeout_seconds,
            outbound_payload.get("assistant_mode", "unknown"),
            extra={
                "failure_category": failure_category,
                "error_type": type(exc).__name__,
                "provider_latency_ms": provider_latency_ms,
                "fallback_latency_ms": fallback_latency_ms,
                "timeout_seconds": timeout_seconds,
                "assistant_mode": outbound_payload.get("assistant_mode", "unknown"),
            },
        )

    outbound_time = datetime.now(timezone.utc)
    outbound_msg = Message(
        store_id=resolved_store_id,
        conversation_id=conversation.id,
        platform="whatsapp",
        direction="outbound",
        sender_type="ai",
        message_type="text",
        body=outbound_body,
        payload_json=outbound_payload,
        sent_at=outbound_time,
    )
    conversation.last_message_at = outbound_time
    db.add(outbound_msg)
    db.commit()

    refreshed = _load_conversation_or_404(
        db,
        store_id=resolved_store_id,
        channel_id=channel.id,
        conversation_id=conversation.id,
    )
    return SimulatorMessageExchangeResponse(
        conversation=_to_conversation_summary(refreshed),
        appended_messages=[
            SimulatorMessageResponse.model_validate(inbound_msg),
            SimulatorMessageResponse.model_validate(outbound_msg),
        ],
    )


@router.post(
    "/conversations/{conversation_id}/check-stock",
    response_model=SimulatorMessageExchangeResponse,
)
def simulator_check_stock(
    conversation_id: uuid.UUID,
    payload: SimulatorCheckStockRequest,
    db: Session = Depends(get_db),
) -> SimulatorMessageExchangeResponse:
    """Check real inventory for a buyer-selected product and quantity via check_stock_availability."""
    from app.assistant.permissions import AssistantNotFoundError
    from app.assistant.schemas import AssistantContext, CheckStockInput
    from app.assistant.tools import check_stock_availability

    resolved_store_id = _ensure_demo_store_match(db, payload.store_id)
    channel = _get_or_create_demo_whatsapp_channel(db, resolved_store_id)
    conversation = _load_conversation_or_404(
        db,
        store_id=resolved_store_id,
        channel_id=channel.id,
        conversation_id=conversation_id,
    )

    product = db.scalar(
        select(Product).where(
            Product.id == payload.product_id,
            Product.store_id == resolved_store_id,
        )
    )
    if product is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found in this store.",
        )

    buyer_ctx = AssistantContext(
        store_id=resolved_store_id,
        role="buyer",
        customer_id=conversation.customer_id,
    )
    try:
        stock_info = check_stock_availability(
            db,
            buyer_ctx,
            CheckStockInput(product_id=payload.product_id),
        )
    except AssistantNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

    available_qty = stock_info.available_quantity
    can_order = (
        stock_info.is_active
        and available_qty is not None
        and available_qty >= payload.quantity
    )

    inbound_time = datetime.now(timezone.utc)
    inbound_msg = Message(
        store_id=resolved_store_id,
        conversation_id=conversation.id,
        platform="whatsapp",
        direction="inbound",
        sender_type="customer",
        message_type="interactive",
        body=f"Check stock for {product.name} (Qty: {payload.quantity})",
        payload_json={
            "demo_mode": True,
            "action": "select_product",
            "product_id": str(product.id),
            "quantity": payload.quantity,
        },
        sent_at=inbound_time,
    )
    db.add(inbound_msg)

    if not stock_info.is_active:
        reply_body = f"{product.name} is currently inactive and cannot be ordered."
    elif available_qty is None:
        reply_body = f"Inventory is not tracked for {product.name}, so it cannot be ordered right now."
    elif available_qty == 0:
        reply_body = f"{product.name} is currently out of stock (0 available)."
    elif available_qty < payload.quantity:
        reply_body = (
            f"Insufficient stock for {product.name}: requested {payload.quantity}, "
            f"but only {available_qty} available."
        )
    else:
        estimated_total = (product.price * payload.quantity).quantize(Decimal("0.01"))
        reply_body = (
            f"{product.name} is in stock ({available_qty} available). "
            f"{payload.quantity} × {product.price} {product.currency} = {estimated_total} {product.currency}. "
            "Enter your delivery address below to confirm your order."
        )

    outbound_time = datetime.now(timezone.utc)
    outbound_msg = Message(
        store_id=resolved_store_id,
        conversation_id=conversation.id,
        platform="whatsapp",
        direction="outbound",
        sender_type="ai",
        message_type="interactive",
        body=reply_body,
        payload_json={
            "demo_mode": True,
            "action": "stock_check",
            "product_id": str(product.id),
            "product_name": product.name,
            "sku": product.sku,
            "unit_price": str(product.price),
            "currency": product.currency,
            "quantity": payload.quantity,
            "available_quantity": available_qty,
            "stock_status": stock_info.stock_status,
            "is_active": stock_info.is_active,
            "can_order": can_order,
        },
        sent_at=outbound_time,
    )
    conversation.last_message_at = outbound_time
    db.add(outbound_msg)
    db.commit()

    refreshed = _load_conversation_or_404(
        db,
        store_id=resolved_store_id,
        channel_id=channel.id,
        conversation_id=conversation.id,
    )
    return SimulatorMessageExchangeResponse(
        conversation=_to_conversation_summary(refreshed),
        appended_messages=[
            SimulatorMessageResponse.model_validate(inbound_msg),
            SimulatorMessageResponse.model_validate(outbound_msg),
        ],
    )


@router.post(
    "/conversations/{conversation_id}/confirm-order",
    response_model=SimulatorMessageExchangeResponse,
)
def simulator_confirm_order(
    conversation_id: uuid.UUID,
    payload: SimulatorConfirmOrderRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> SimulatorMessageExchangeResponse:
    """Confirm and place an idempotent order through the shared storefront checkout logic."""
    resolved_store_id = _ensure_demo_store_match(db, payload.store_id)
    channel = _get_or_create_demo_whatsapp_channel(db, resolved_store_id)
    conversation = _load_conversation_or_404(
        db,
        store_id=resolved_store_id,
        channel_id=channel.id,
        conversation_id=conversation_id,
    )

    customer = conversation.customer
    if not customer.phone:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Conversation customer does not have a valid phone number.",
        )

    checkout_request = StorefrontCheckoutRequest(
        checkout_token=payload.checkout_token,
        name=customer.name or "WhatsApp Buyer",
        phone=customer.phone,
        email=customer.email,
        delivery_address=payload.delivery_address,
        items=[
            StorefrontCheckoutItemRequest(
                product_id=payload.product_id,
                quantity=payload.quantity,
            )
        ],
    )

    order_result, created_new = execute_storefront_checkout(
        db,
        store_id=resolved_store_id,
        payload=checkout_request,
        channel_id=channel.id,
        conversation_id=conversation.id,
    )

    if not created_new:
        refreshed = _load_conversation_or_404(
            db,
            store_id=resolved_store_id,
            channel_id=channel.id,
            conversation_id=conversation.id,
        )
        return SimulatorMessageExchangeResponse(
            conversation=_to_conversation_summary(refreshed),
            appended_messages=[],
            order=order_result,
            created_new_order=False,
        )

    response.status_code = status.HTTP_201_CREATED
    inbound_time = datetime.now(timezone.utc)
    inbound_msg = Message(
        store_id=resolved_store_id,
        conversation_id=conversation.id,
        platform="whatsapp",
        direction="inbound",
        sender_type="customer",
        message_type="text",
        body=f"Confirm order × {payload.quantity} · Deliver to: {payload.delivery_address}",
        payload_json={
            "demo_mode": True,
            "action": "confirm_order",
            "product_id": str(payload.product_id),
            "quantity": payload.quantity,
        },
        sent_at=inbound_time,
    )
    db.add(inbound_msg)

    outbound_time = datetime.now(timezone.utc)
    outbound_msg = Message(
        store_id=resolved_store_id,
        conversation_id=conversation.id,
        platform="whatsapp",
        direction="outbound",
        sender_type="ai",
        message_type="interactive",
        body=(
            f"Order confirmed! Order #{order_result.order_number} · "
            f"Total: {order_result.total_amount} {order_result.currency} · "
            f"Status: {order_result.status}."
        ),
        payload_json={
            "demo_mode": True,
            "action": "order_confirmed",
            "order": order_result.model_dump(mode="json"),
        },
        sent_at=outbound_time,
    )
    conversation.last_message_at = outbound_time
    db.add(outbound_msg)
    db.commit()

    refreshed = _load_conversation_or_404(
        db,
        store_id=resolved_store_id,
        channel_id=channel.id,
        conversation_id=conversation.id,
    )
    return SimulatorMessageExchangeResponse(
        conversation=_to_conversation_summary(refreshed),
        appended_messages=[
            SimulatorMessageResponse.model_validate(inbound_msg),
            SimulatorMessageResponse.model_validate(outbound_msg),
        ],
        order=order_result,
        created_new_order=True,
    )
