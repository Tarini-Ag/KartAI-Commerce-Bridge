"""Buyer-facing storefront checkout API routes (v1)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.api.v1.demo import resolve_configured_demo_store
from app.api.v1.orders import create_store_order
from app.db import get_db
from app.models.channel import Channel
from app.models.conversation import Conversation
from app.models.customer import Customer
from app.models.order import Order
from app.models.store import Store
from app.schemas.order import OrderCreate, OrderItemCreate, OrderStatus
from app.schemas.storefront import (
    StorefrontCheckoutItemResponse,
    StorefrontCheckoutRequest,
    StorefrontCheckoutResponse,
)

router = APIRouter(prefix="/storefront", tags=["storefront"])


def _checkout_order_number(checkout_token: uuid.UUID) -> str:
    return f"CHK-{checkout_token.hex.upper()}"


def _format_delivery_note(delivery_address: str) -> str:
    return f"Delivery Address: {delivery_address}"


def _to_checkout_response(order: Order) -> StorefrontCheckoutResponse:
    status_value: OrderStatus = order.status  # type: ignore[assignment]
    return StorefrontCheckoutResponse(
        order_id=order.id,
        order_number=order.order_number,
        status=status_value,
        total_amount=order.total_amount,
        currency=order.currency,
        placed_at=order.placed_at,
        items=[
            StorefrontCheckoutItemResponse.model_validate(item)
            for item in order.items
        ],
    )


def _find_existing_checkout_order(
    db: Session,
    *,
    store_id: uuid.UUID,
    order_number: str,
) -> Order | None:
    return db.scalar(
        select(Order)
        .options(selectinload(Order.items), selectinload(Order.customer))
        .where(
            Order.store_id == store_id,
            Order.order_number == order_number,
        )
    )


def _assert_checkout_payload_matches(
    existing_order: Order,
    payload: StorefrontCheckoutRequest,
    delivery_note: str,
) -> None:
    """Reject reuse of an existing checkout_token with a different cart or buyer payload."""
    existing_cart = {
        (item.product_id, item.quantity)
        for item in existing_order.items
    }
    requested_cart = {
        (item.product_id, item.quantity)
        for item in payload.items
    }
    if existing_cart != requested_cart:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This checkout_token was already used for a different cart.",
        )

    customer = existing_order.customer
    if (
        customer.phone != payload.phone
        or customer.name != payload.name
        or existing_order.notes != delivery_note
        or (payload.email is not None and customer.email != payload.email)
        or (payload.email is None and customer.email is not None)
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This checkout_token was already used with different buyer details.",
        )


def _upsert_checkout_customer(
    db: Session,
    *,
    store_id: uuid.UUID,
    payload: StorefrontCheckoutRequest,
    verified_customer: Customer | None = None,
) -> Customer:
    """Find customer by (store_id, phone) or create one, preserving unrelated metadata."""
    if (
        verified_customer is not None
        and verified_customer.store_id == store_id
        and verified_customer.phone == payload.phone
    ):
        customer = verified_customer
    else:
        customer = db.scalar(
            select(Customer).where(
                Customer.store_id == store_id,
                Customer.phone == payload.phone,
            )
        )

    if customer is not None:
        changed = False
        if payload.email is not None and (
            customer.email is None or customer.email.lower() != payload.email.lower()
        ):
            email_owner = db.scalar(
                select(Customer.id).where(
                    Customer.store_id == store_id,
                    func.lower(Customer.email) == payload.email.lower(),
                    Customer.id != customer.id,
                )
            )
            if email_owner is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="A customer with this email address already exists in this store.",
                )
            customer.email = payload.email
            changed = True

        if customer.name != payload.name:
            customer.name = payload.name
            changed = True
        existing_meta = dict(customer.metadata_json or {})
        if existing_meta.get("delivery_address") != payload.delivery_address:
            existing_meta["delivery_address"] = payload.delivery_address
            customer.metadata_json = existing_meta
            changed = True
        if changed:
            db.flush()
        return customer

    if payload.email is not None:
        email_owner = db.scalar(
            select(Customer.id).where(
                Customer.store_id == store_id,
                func.lower(Customer.email) == payload.email.lower(),
            )
        )
        if email_owner is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A customer with this email address already exists in this store.",
            )

    customer = Customer(
        store_id=store_id,
        name=payload.name,
        phone=payload.phone,
        email=payload.email,
        metadata_json={"delivery_address": payload.delivery_address},
    )
    db.add(customer)
    db.flush()
    return customer


def execute_storefront_checkout(
    db: Session,
    *,
    store_id: uuid.UUID,
    payload: StorefrontCheckoutRequest,
    channel_id: uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
    verified_store: Store | None = None,
    verified_customer: Customer | None = None,
    verified_channel: Channel | None = None,
    verified_conversation: Conversation | None = None,
) -> tuple[StorefrontCheckoutResponse, bool]:
    """Execute idempotent storefront checkout and return (response, created_new_order)."""
    order_number = _checkout_order_number(payload.checkout_token)
    delivery_note = _format_delivery_note(payload.delivery_address)

    existing = _find_existing_checkout_order(
        db,
        store_id=store_id,
        order_number=order_number,
    )
    if existing is not None:
        _assert_checkout_payload_matches(existing, payload, delivery_note)
        return _to_checkout_response(existing), False

    # Single atomic transaction across customer upsert, inventory locking, and order creation;
    # retry once on concurrent unique-constraint collision to serve idempotent replay or 409.
    for attempt in range(2):
        try:
            customer = _upsert_checkout_customer(
                db,
                store_id=store_id,
                payload=payload,
                verified_customer=verified_customer,
            )
            order_payload = OrderCreate(
                store_id=store_id,
                customer_id=customer.id,
                channel_id=channel_id,
                conversation_id=conversation_id,
                order_number=order_number,
                notes=delivery_note,
                items=[
                    OrderItemCreate(product_id=item.product_id, quantity=item.quantity)
                    for item in payload.items
                ],
            )
            created_order = create_store_order(
                db,
                order_payload,
                commit=False,
                handle_integrity_error=False,
                verified_store=verified_store,
                verified_customer=customer,
                verified_channel=verified_channel,
                verified_conversation=verified_conversation,
            )
            db.commit()

            if created_order.placed_at is None or not created_order.items:
                loaded_order = _find_existing_checkout_order(
                    db,
                    store_id=store_id,
                    order_number=created_order.order_number,
                )
                if loaded_order is None:
                    raise HTTPException(
                        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                        detail="Order was created but could not be reloaded.",
                    )
                return _to_checkout_response(loaded_order), True
            return _to_checkout_response(created_order), True
        except HTTPException as exc:
            db.rollback()
            # Map order_number conflict raised before flush into idempotent replay / payload check.
            if exc.status_code == status.HTTP_409_CONFLICT:
                concurrent_order = _find_existing_checkout_order(
                    db,
                    store_id=store_id,
                    order_number=order_number,
                )
                if concurrent_order is not None:
                    _assert_checkout_payload_matches(
                        concurrent_order, payload, delivery_note
                    )
                    return _to_checkout_response(concurrent_order), False
            raise
        except IntegrityError as exc:
            db.rollback()
            concurrent_order = _find_existing_checkout_order(
                db,
                store_id=store_id,
                order_number=order_number,
            )
            if concurrent_order is not None:
                _assert_checkout_payload_matches(
                    concurrent_order, payload, delivery_note
                )
                return _to_checkout_response(concurrent_order), False

            if attempt == 0:
                existing_phone_customer = db.scalar(
                    select(Customer.id).where(
                        Customer.store_id == store_id,
                        Customer.phone == payload.phone,
                    )
                )
                if existing_phone_customer is not None:
                    continue

            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Checkout conflicted with an existing customer or order record.",
            ) from exc

    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="Checkout conflicted with a concurrent request.",
    )


@router.post(
    "/checkout",
    response_model=StorefrontCheckoutResponse,
    status_code=status.HTTP_201_CREATED,
)
def storefront_checkout(
    payload: StorefrontCheckoutRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> StorefrontCheckoutResponse:
    """Place an idempotent storefront order in the configured local demo store."""
    store = resolve_configured_demo_store(db)
    checkout_result, created = execute_storefront_checkout(
        db,
        store_id=store.id,
        payload=payload,
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return checkout_result
