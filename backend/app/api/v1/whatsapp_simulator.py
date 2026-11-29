"""WhatsApp Simulator (Demo Mode) API routes (v1) reusing shared simulator services."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.v1.simulator_shared import (
    build_conversation_summary,
    ensure_demo_store_match,
    execute_simulator_confirm_order,
    execute_simulator_message_turn,
    execute_simulator_stock_check,
    fetch_ordered_conversation_messages,
    get_or_create_demo_channel,
    get_platform_conversation_detail,
    list_platform_conversations,
    load_conversation_or_404,
)
from app.db import get_db
from app.models.conversation import Conversation
from app.models.customer import Customer
from app.models.message import Message
from app.schemas.whatsapp_simulator import (
    SimulatorCheckStockRequest,
    SimulatorConfirmOrderRequest,
    SimulatorConversationDetailResponse,
    SimulatorConversationListResponse,
    SimulatorMessageExchangeResponse,
    SimulatorMessageResponse,
    SimulatorSendMessageRequest,
    SimulatorStartConversationRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/simulator/whatsapp", tags=["whatsapp-simulator"])


def get_simulator_assistant_provider_override() -> Any:
    """Hook allowing tests to inject a deterministic mock AssistantProvider."""
    return None


def _upsert_whatsapp_customer(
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


@router.get(
    "/conversations",
    response_model=SimulatorConversationListResponse,
)
def list_simulator_conversations(
    store_id: uuid.UUID = Query(..., description="Configured demo store UUID."),
    db: Session = Depends(get_db),
) -> SimulatorConversationListResponse:
    """List persisted WhatsApp simulator conversations with latest message previews."""
    demo_store = ensure_demo_store_match(db, store_id, platform="whatsapp")
    return list_platform_conversations(db, demo_store=demo_store, platform="whatsapp")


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
    demo_store = ensure_demo_store_match(db, payload.store_id, platform="whatsapp")
    channel = get_or_create_demo_channel(db, demo_store.id, "whatsapp")

    customer = _upsert_whatsapp_customer(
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
        ordered_messages = fetch_ordered_conversation_messages(db, existing.id)
        last_preview = ordered_messages[-1].body if ordered_messages else None
        return SimulatorConversationDetailResponse(
            conversation=build_conversation_summary(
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
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(Conversation).where(
                Conversation.store_id == demo_store.id,
                Conversation.channel_id == channel.id,
                Conversation.external_thread_id == f"sim:{customer.phone or customer.id}",
            )
        )
        if existing is not None:
            response.status_code = status.HTTP_200_OK
            ordered_messages = fetch_ordered_conversation_messages(db, existing.id)
            last_preview = ordered_messages[-1].body if ordered_messages else None
            return SimulatorConversationDetailResponse(
                conversation=build_conversation_summary(
                    existing,
                    customer=existing.customer,
                    last_message_preview=last_preview,
                ),
                messages=[
                    SimulatorMessageResponse.model_validate(msg)
                    for msg in ordered_messages
                ],
            )
        raise

    return SimulatorConversationDetailResponse(
        conversation=build_conversation_summary(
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
    """Fetch a single WhatsApp simulator conversation and its persisted messages."""
    demo_store = ensure_demo_store_match(db, store_id, platform="whatsapp")
    return get_platform_conversation_detail(
        db,
        demo_store=demo_store,
        conversation_id=conversation_id,
        platform="whatsapp",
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
    demo_store = ensure_demo_store_match(db, payload.store_id, platform="whatsapp")
    conversation = load_conversation_or_404(
        db,
        store_id=demo_store.id,
        conversation_id=conversation_id,
        platform="whatsapp",
    )
    return await execute_simulator_message_turn(
        db=db,
        demo_store=demo_store,
        conversation=conversation,
        platform="whatsapp",
        message_text=payload.message,
        provider_override=provider_override,
        route_logger=logger,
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
    """Check real DB stock for a buyer-selected product + quantity and persist the exchange."""
    demo_store = ensure_demo_store_match(db, payload.store_id, platform="whatsapp")
    conversation = load_conversation_or_404(
        db,
        store_id=demo_store.id,
        conversation_id=conversation_id,
        platform="whatsapp",
    )
    return execute_simulator_stock_check(
        db=db,
        demo_store=demo_store,
        conversation=conversation,
        platform="whatsapp",
        product_id=payload.product_id,
        quantity=payload.quantity,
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
    demo_store = ensure_demo_store_match(db, payload.store_id, platform="whatsapp")
    conversation = load_conversation_or_404(
        db,
        store_id=demo_store.id,
        conversation_id=conversation_id,
        platform="whatsapp",
    )
    exchange, created_new = execute_simulator_confirm_order(
        db=db,
        demo_store=demo_store,
        conversation=conversation,
        platform="whatsapp",
        checkout_token=payload.checkout_token,
        product_id=payload.product_id,
        quantity=payload.quantity,
        delivery_address=payload.delivery_address,
    )
    if created_new:
        response.status_code = status.HTTP_201_CREATED
    return exchange
