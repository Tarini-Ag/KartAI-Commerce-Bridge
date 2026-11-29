"""WhatsApp Simulator (Demo Mode) API routes (v1) reusing buyer tools and storefront checkout."""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.api.v1.demo import resolve_configured_demo_store
from app.api.v1.deps import escape_like
from app.api.v1.storefront import execute_storefront_checkout
from app.db import get_db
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
_ORDER_TRACKING_INTENT_PATTERN = re.compile(
    r"(?:\bwhere(?:'s|\s+is)\s+my\s+order\b|\btrack\s+(?:my\s+)?order\b|"
    r"\b(?:what(?:'s|\s+is)\s+(?:my\s+)?|check\s+(?:my\s+)?|show\s+(?:my\s+)?)?order\s+status\b|"
    r"\bstatus\s+of\s+my\s+order\b|\bcheck\s+my\s+order\b|"
    r"\b(?:my\s+)?(?:latest|recent|last)\s+order\b)",
    re.IGNORECASE,
)


def _format_whatsapp_money(amount: Decimal | str | int | float, currency: str) -> str:
    """Format monetary totals naturally for WhatsApp buyer messages."""
    quantized = Decimal(str(amount)).quantize(Decimal("0.01"))
    if quantized == quantized.to_integral():
        amount_text = f"{quantized:,.0f}"
    else:
        amount_text = f"{quantized:,.2f}"
    if currency.upper() == "INR":
        return f"₹{amount_text}"
    return f"{currency} {amount_text}"


def _format_tracked_order_reply(tracked: Any) -> str:
    """Render a buyer-safe WhatsApp status message strictly from real DB order fields."""
    items_summary = ", ".join(
        f"{item.product_name} × {item.quantity}" for item in tracked.items
    )
    total_text = _format_whatsapp_money(tracked.total_amount, tracked.currency)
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


def _ensure_demo_store_match(db: Session, requested_store_id: uuid.UUID) -> Store:
    demo_store = resolve_configured_demo_store(db)
    if requested_store_id != demo_store.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="WhatsApp Simulator access is restricted to the configured demo store.",
        )
    return demo_store


def _simulator_channel_external_id(store_id: uuid.UUID) -> str:
    return f"whatsapp-sim-{store_id}"


def _get_or_create_demo_whatsapp_channel(db: Session, store_id: uuid.UUID) -> Channel:
    external_id = _simulator_channel_external_id(store_id)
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
        changed = False
        if customer.name != name:
            customer.name = name
            changed = True
        if customer.phone is None:
            customer.phone = phone
            changed = True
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
                changed = True
        merged_meta = dict(customer.metadata_json or {})
        if "source" not in merged_meta:
            merged_meta["source"] = "whatsapp_simulator_demo"
            customer.metadata_json = merged_meta
            changed = True
        if changed:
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
    conversation_id: uuid.UUID,
) -> Conversation:
    """Load simulator conversation + customer + channel in one JOIN without pulling all messages."""
    external_id = _simulator_channel_external_id(store_id)
    conversation = db.scalar(
        select(Conversation)
        .join(Channel, Conversation.channel_id == Channel.id)
        .options(joinedload(Conversation.customer), joinedload(Conversation.channel))
        .where(
            Conversation.id == conversation_id,
            Conversation.store_id == store_id,
            Channel.store_id == store_id,
            Channel.provider == "whatsapp",
            Channel.external_account_id == external_id,
        )
    )
    if conversation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="WhatsApp simulator conversation not found.",
        )
    return conversation


def _truncate_preview(raw_body: str | None) -> str | None:
    if raw_body and len(raw_body) > 120:
        return f"{raw_body[:117]}..."
    return raw_body


def _build_conversation_summary(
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
        last_message_preview=_truncate_preview(last_message_preview),
        created_at=conversation.created_at,
    )


def _fetch_latest_message_preview(db: Session, conversation_id: uuid.UUID) -> str | None:
    return db.scalar(
        select(Message.body)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.sent_at.desc(), Message.created_at.desc(), Message.id.desc())
        .limit(1)
    )


def _fetch_ordered_conversation_messages(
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

    query, min_price, max_price, _ = _extract_search_intent(raw_message)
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


@router.get(
    "/conversations",
    response_model=SimulatorConversationListResponse,
)
def list_simulator_conversations(
    store_id: uuid.UUID = Query(..., description="Configured demo store UUID."),
    db: Session = Depends(get_db),
) -> SimulatorConversationListResponse:
    """List persisted WhatsApp simulator conversations with latest message previews."""
    demo_store = _ensure_demo_store_match(db, store_id)
    channel = _get_or_create_demo_whatsapp_channel(db, demo_store.id)

    conversations = list(
        db.scalars(
            select(Conversation)
            .options(joinedload(Conversation.customer))
            .where(
                Conversation.store_id == demo_store.id,
                Conversation.channel_id == channel.id,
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
            _build_conversation_summary(
                conv,
                last_message_preview=latest_previews.get(conv.id),
            )
            for conv in conversations
        ],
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
    demo_store = _ensure_demo_store_match(db, payload.store_id)
    channel = _get_or_create_demo_whatsapp_channel(db, demo_store.id)

    customer = _upsert_simulator_customer(
        db,
        store_id=demo_store.id,
        name=payload.name,
        phone=payload.phone,
    )

    existing = db.scalar(
        select(Conversation)
        .where(
            Conversation.store_id == demo_store.id,
            Conversation.channel_id == channel.id,
            Conversation.customer_id == customer.id,
            Conversation.status == "open",
        )
        .order_by(Conversation.created_at.desc())
        .limit(1)
    )
    if existing is not None:
        if db.new or db.dirty or db.deleted:
            db.commit()
        response.status_code = status.HTTP_200_OK
        ordered_messages = _fetch_ordered_conversation_messages(db, existing.id)
        last_preview = ordered_messages[-1].body if ordered_messages else None
        return SimulatorConversationDetailResponse(
            conversation=_build_conversation_summary(
                existing,
                customer=customer,
                last_message_preview=last_preview,
            ),
            messages=[
                SimulatorMessageResponse.model_validate(msg)
                for msg in ordered_messages
            ],
        )

    now = datetime.now(timezone.utc)
    conversation = Conversation(
        store_id=demo_store.id,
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
        store_id=demo_store.id,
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

    return SimulatorConversationDetailResponse(
        conversation=_build_conversation_summary(
            conversation,
            customer=customer,
            last_message_preview=welcome.body,
        ),
        messages=[SimulatorMessageResponse.model_validate(welcome)],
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
    demo_store = _ensure_demo_store_match(db, store_id)
    conversation = _load_conversation_or_404(
        db,
        store_id=demo_store.id,
        conversation_id=conversation_id,
    )
    ordered_messages = _fetch_ordered_conversation_messages(db, conversation.id)
    last_preview = ordered_messages[-1].body if ordered_messages else None
    return SimulatorConversationDetailResponse(
        conversation=_build_conversation_summary(
            conversation,
            last_message_preview=last_preview,
        ),
        messages=[
            SimulatorMessageResponse.model_validate(msg)
            for msg in ordered_messages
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

    demo_store = _ensure_demo_store_match(db, payload.store_id)
    resolved_store_id = demo_store.id
    conversation = _load_conversation_or_404(
        db,
        store_id=resolved_store_id,
        conversation_id=conversation_id,
    )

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
        platform="whatsapp",
        direction="inbound",
        sender_type="customer",
        message_type="text",
        body=payload.message,
        payload_json={"demo_mode": True},
        sent_at=inbound_time,
    )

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
                verified_store=demo_store,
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
                    verified_store=demo_store,
                )
                outbound_body = _format_tracked_order_reply(tracked)
                outbound_payload["assistant_mode"] = "tool_fallback"
                outbound_payload["tracked_order"] = tracked.model_dump(mode="json")
            except AssistantError:
                outbound_body = (
                    f"No order matching '#{order_number}' was found for your account."
                )
                outbound_payload["assistant_mode"] = "tool_fallback"
        elif _ORDER_TRACKING_INTENT_PATTERN.search(payload.message):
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
                outbound_body = _format_tracked_order_reply(tracked)
                outbound_payload["assistant_mode"] = "tool_fallback"
                outbound_payload["tracked_order"] = tracked.model_dump(mode="json")
            else:
                outbound_body = (
                    "You haven't placed an order with us yet. "
                    "Tell me what you're looking for and I'll help you browse our catalogue!"
                )
                outbound_payload["assistant_mode"] = "tool_fallback"
        else:
            cards = _run_buyer_catalog_search(
                db,
                store_id=resolved_store_id,
                customer_id=conversation.customer_id,
                raw_message=payload.message,
                verified_store=demo_store,
            )
            if cards:
                price_note = (
                    f" under {max_price}" if max_price is not None else ""
                )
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
    if outbound_time <= inbound_time:
        outbound_time = inbound_time + timedelta(microseconds=1)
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
    db.add_all([inbound_msg, outbound_msg])
    db.commit()

    return SimulatorMessageExchangeResponse(
        conversation=_build_conversation_summary(
            conversation,
            customer=conversation.customer,
            last_message_preview=outbound_msg.body,
        ),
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
    """Check real inventory for a buyer-selected product and quantity via check_stock_with_product."""
    from app.assistant.permissions import AssistantNotFoundError
    from app.assistant.schemas import AssistantContext, CheckStockInput
    from app.assistant.tools import check_stock_with_product

    demo_store = _ensure_demo_store_match(db, payload.store_id)
    resolved_store_id = demo_store.id
    conversation = _load_conversation_or_404(
        db,
        store_id=resolved_store_id,
        conversation_id=conversation_id,
    )

    buyer_ctx = AssistantContext(
        store_id=resolved_store_id,
        role="buyer",
        customer_id=conversation.customer_id,
    )
    try:
        product, stock_info = check_stock_with_product(
            db,
            buyer_ctx,
            CheckStockInput(product_id=payload.product_id),
            verified_store=demo_store,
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
    if outbound_time <= inbound_time:
        outbound_time = inbound_time + timedelta(microseconds=1)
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
    db.add_all([inbound_msg, outbound_msg])
    db.commit()

    return SimulatorMessageExchangeResponse(
        conversation=_build_conversation_summary(
            conversation,
            customer=conversation.customer,
            last_message_preview=outbound_msg.body,
        ),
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
    demo_store = _ensure_demo_store_match(db, payload.store_id)
    resolved_store_id = demo_store.id
    conversation = _load_conversation_or_404(
        db,
        store_id=resolved_store_id,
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
        channel_id=conversation.channel_id,
        conversation_id=conversation.id,
        verified_store=demo_store,
        verified_customer=customer,
        verified_channel=conversation.channel,
        verified_conversation=conversation,
    )

    if not created_new:
        latest_preview = _fetch_latest_message_preview(db, conversation.id)
        return SimulatorMessageExchangeResponse(
            conversation=_build_conversation_summary(
                conversation,
                customer=customer,
                last_message_preview=latest_preview,
            ),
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

    outbound_time = datetime.now(timezone.utc)
    if outbound_time <= inbound_time:
        outbound_time = inbound_time + timedelta(microseconds=1)
    items_summary = ", ".join(
        f"{item.product_name} × {item.quantity}" for item in order_result.items
    )
    total_text = _format_whatsapp_money(
        order_result.total_amount, order_result.currency
    )
    confirmation_body = "\n".join(
        [
            "Your order has been placed successfully!",
            "",
            f"Order ID: #{order_result.order_number}",
            f"Item: {items_summary}",
            f"Total: {total_text}",
            f"Delivery Address: {payload.delivery_address}",
            f"Status: {str(order_result.status).capitalize()}",
            "",
            "Thank you for shopping with us! You can message us anytime to check your order status.",
        ]
    )
    outbound_msg = Message(
        store_id=resolved_store_id,
        conversation_id=conversation.id,
        platform="whatsapp",
        direction="outbound",
        sender_type="ai",
        message_type="interactive",
        body=confirmation_body,
        payload_json={
            "demo_mode": True,
            "action": "order_confirmed",
            "delivery_address": payload.delivery_address,
            "order": order_result.model_dump(mode="json"),
        },
        sent_at=outbound_time,
    )
    conversation.last_message_at = outbound_time
    db.add_all([inbound_msg, outbound_msg])
    db.commit()

    return SimulatorMessageExchangeResponse(
        conversation=_build_conversation_summary(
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
    )
