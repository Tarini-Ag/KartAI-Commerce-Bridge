"""Instagram DM Simulator (Demo Mode) API routes (v1) reusing shared commerce services."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, select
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
from app.schemas.instagram_simulator import (
    SimulatorInstagramConfirmOrderRequest,
    SimulatorInstagramStartConversationRequest,
)
from app.schemas.whatsapp_simulator import (
    SimulatorCheckStockRequest,
    SimulatorConversationDetailResponse,
    SimulatorConversationListResponse,
    SimulatorMessageExchangeResponse,
    SimulatorMessageResponse,
    SimulatorSendMessageRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/simulator/instagram", tags=["instagram-simulator"])


def get_instagram_simulator_assistant_provider_override() -> Any:
    """Hook allowing tests to inject a deterministic mock AssistantProvider."""
    return None


def _upsert_instagram_customer(
    db: Session,
    *,
    store_id: uuid.UUID,
    instagram_handle: str,
    name: str | None = None,
    phone: str | None = None,
) -> Customer:
    """Resolve or create an Instagram customer without overwriting verified details or merging by name."""
    by_ig = db.scalar(
        select(Customer).where(
            Customer.store_id == store_id,
            func.lower(Customer.instagram_id) == instagram_handle,
        )
    )
    by_phone = (
        db.scalar(
            select(Customer).where(
                Customer.store_id == store_id,
                Customer.phone == phone,
            )
        )
        if phone is not None
        else None
    )

    if by_ig is not None and by_phone is not None and by_ig.id != by_phone.id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "The supplied phone number belongs to a different verified customer "
                "in this store."
            ),
        )

    if by_ig is not None:
        changed = False
        if by_ig.name is None and name:
            by_ig.name = name
            changed = True
        if by_ig.phone is None and phone is not None:
            by_ig.phone = phone
            changed = True
        merged_meta = dict(by_ig.metadata_json or {})
        if "source" not in merged_meta:
            merged_meta["source"] = "instagram_simulator_demo"
            by_ig.metadata_json = merged_meta
            changed = True
        if changed:
            db.flush()
        return by_ig

    if by_phone is not None:
        if (
            by_phone.instagram_id is not None
            and by_phone.instagram_id.lower() != instagram_handle
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "This phone number is already linked to a different Instagram handle "
                    "in this store."
                ),
            )
        changed = False
        if by_phone.instagram_id is None:
            by_phone.instagram_id = instagram_handle
            changed = True
        if by_phone.name is None and name:
            by_phone.name = name
            changed = True
        merged_meta = dict(by_phone.metadata_json or {})
        if "source" not in merged_meta:
            merged_meta["source"] = "instagram_simulator_demo"
            by_phone.metadata_json = merged_meta
            changed = True
        if changed:
            db.flush()
        return by_phone

    customer = Customer(
        store_id=store_id,
        name=name or f"@{instagram_handle}",
        phone=phone,
        instagram_id=instagram_handle,
        metadata_json={"source": "instagram_simulator_demo"},
    )
    db.add(customer)
    db.flush()
    return customer


@router.get(
    "/conversations",
    response_model=SimulatorConversationListResponse,
)
def list_instagram_conversations(
    store_id: uuid.UUID = Query(..., description="Configured demo store UUID."),
    db: Session = Depends(get_db),
) -> SimulatorConversationListResponse:
    """List persisted Instagram DM simulator conversations with latest previews."""
    demo_store = ensure_demo_store_match(db, store_id, platform="instagram")
    return list_platform_conversations(
        db, demo_store=demo_store, platform="instagram"
    )


@router.post(
    "/conversations",
    response_model=SimulatorConversationDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
def start_instagram_conversation(
    payload: SimulatorInstagramStartConversationRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> SimulatorConversationDetailResponse:
    """Create or resume a persisted Instagram DM simulator thread for a buyer."""
    demo_store = ensure_demo_store_match(db, payload.store_id, platform="instagram")
    channel = get_or_create_demo_channel(db, demo_store.id, "instagram")

    customer = _upsert_instagram_customer(
        db,
        store_id=demo_store.id,
        instagram_handle=payload.instagram_handle,
        name=payload.name,
        phone=payload.phone,
    )

    existing = db.scalar(
        select(Conversation)
        .where(
            Conversation.store_id == demo_store.id,
            Conversation.channel_id == channel.id,
            Conversation.platform == "instagram",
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
    external_thread_id = f"ig-sim:{customer.instagram_id or customer.id}"
    conversation = Conversation(
        store_id=demo_store.id,
        channel_id=channel.id,
        customer_id=customer.id,
        platform="instagram",
        external_thread_id=external_thread_id,
        status="open",
        last_message_at=now,
    )
    db.add(conversation)
    db.flush()

    welcome = Message(
        store_id=demo_store.id,
        conversation_id=conversation.id,
        platform="instagram",
        direction="outbound",
        sender_type="ai",
        message_type="text",
        body=(
            f"Welcome to {demo_store.name} on Instagram DM! "
            "Ask me to recommend products (for example: \"Show me silver earrings under 500\"), "
            "check live stock, place an order, or check your order status."
        ),
        payload_json={"demo_mode": True, "platform": "instagram", "action": "welcome"},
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
                Conversation.external_thread_id == external_thread_id,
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
def get_instagram_conversation(
    conversation_id: uuid.UUID,
    store_id: uuid.UUID = Query(..., description="Configured demo store UUID."),
    db: Session = Depends(get_db),
) -> SimulatorConversationDetailResponse:
    """Fetch a single Instagram DM simulator conversation and its persisted messages."""
    demo_store = ensure_demo_store_match(db, store_id, platform="instagram")
    return get_platform_conversation_detail(
        db,
        demo_store=demo_store,
        conversation_id=conversation_id,
        platform="instagram",
    )


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=SimulatorMessageExchangeResponse,
)
async def send_instagram_message(
    conversation_id: uuid.UUID,
    payload: SimulatorSendMessageRequest,
    db: Session = Depends(get_db),
    provider_override: Any = Depends(
        get_instagram_simulator_assistant_provider_override
    ),
) -> SimulatorMessageExchangeResponse:
    """Persist an Instagram DM buyer message and respond using live DB buyer tools."""
    demo_store = ensure_demo_store_match(db, payload.store_id, platform="instagram")
    conversation = load_conversation_or_404(
        db,
        store_id=demo_store.id,
        conversation_id=conversation_id,
        platform="instagram",
    )
    return await execute_simulator_message_turn(
        db=db,
        demo_store=demo_store,
        conversation=conversation,
        platform="instagram",
        message_text=payload.message,
        provider_override=provider_override,
        route_logger=logger,
    )


@router.post(
    "/conversations/{conversation_id}/check-stock",
    response_model=SimulatorMessageExchangeResponse,
)
def instagram_check_stock(
    conversation_id: uuid.UUID,
    payload: SimulatorCheckStockRequest,
    db: Session = Depends(get_db),
) -> SimulatorMessageExchangeResponse:
    """Check real DB stock for a buyer-selected product + quantity inside Instagram DM."""
    demo_store = ensure_demo_store_match(db, payload.store_id, platform="instagram")
    conversation = load_conversation_or_404(
        db,
        store_id=demo_store.id,
        conversation_id=conversation_id,
        platform="instagram",
    )
    return execute_simulator_stock_check(
        db=db,
        demo_store=demo_store,
        conversation=conversation,
        platform="instagram",
        product_id=payload.product_id,
        quantity=payload.quantity,
    )


@router.post(
    "/conversations/{conversation_id}/confirm-order",
    response_model=SimulatorMessageExchangeResponse,
)
def instagram_confirm_order(
    conversation_id: uuid.UUID,
    payload: SimulatorInstagramConfirmOrderRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> SimulatorMessageExchangeResponse:
    """Confirm and place an idempotent order from Instagram DM via storefront checkout."""
    demo_store = ensure_demo_store_match(db, payload.store_id, platform="instagram")
    conversation = load_conversation_or_404(
        db,
        store_id=demo_store.id,
        conversation_id=conversation_id,
        platform="instagram",
    )
    exchange, created_new = execute_simulator_confirm_order(
        db=db,
        demo_store=demo_store,
        conversation=conversation,
        platform="instagram",
        checkout_token=payload.checkout_token,
        product_id=payload.product_id,
        quantity=payload.quantity,
        delivery_address=payload.delivery_address,
        contact_phone=payload.phone,
    )
    if created_new:
        response.status_code = status.HTTP_201_CREATED
    return exchange
