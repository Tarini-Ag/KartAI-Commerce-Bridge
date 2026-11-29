"""Store-scoped Order Management API routes (v1)."""

from __future__ import annotations

import math
import secrets
import uuid
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.api.v1.deps import escape_like, get_store_customer_or_404, get_store_or_404
from app.db import get_db
from app.models.channel import Channel
from app.models.conversation import Conversation
from app.models.customer import Customer
from app.models.inventory import Inventory
from app.models.order import Order
from app.models.order_item import OrderItem
from app.models.product import Product
from app.models.store import Store
from app.schemas.order import (
    OrderCreate,
    OrderItemResponse,
    OrderListResponse,
    OrderResponse,
    OrderStatus,
    OrderUpdate,
)

router = APIRouter(prefix="/orders", tags=["orders"])

ALLOWED_STATUS_TRANSITIONS: dict[str, set[str]] = {
    "pending": {"confirmed", "paid", "cancelled"},
    "confirmed": {"paid", "fulfilled", "cancelled"},
    "paid": {"fulfilled", "cancelled", "refunded"},
    "fulfilled": {"refunded"},
    "cancelled": set(),
    "refunded": set(),
}

CANCELLABLE_STATUSES: set[str] = {"pending", "confirmed", "paid"}


def _generate_order_number() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    suffix = secrets.token_hex(3).upper()
    return f"ORD-{stamp}-{suffix}"


def _get_store_order_or_404(
    db: Session,
    store_id: uuid.UUID,
    order_id: uuid.UUID,
    *,
    for_update: bool = False,
    load_items: bool = True,
) -> Order:
    stmt = select(Order).where(
        Order.id == order_id,
        Order.store_id == store_id,
    )
    if load_items:
        stmt = stmt.options(selectinload(Order.items))
    if for_update:
        stmt = stmt.with_for_update()

    order = db.scalar(stmt)
    if order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found.",
        )
    return order


def _validate_optional_store_links(
    db: Session,
    *,
    store_id: uuid.UUID,
    customer_id: uuid.UUID,
    channel_id: uuid.UUID | None,
    conversation_id: uuid.UUID | None,
    verified_channel: Channel | None = None,
    verified_conversation: Conversation | None = None,
) -> None:
    if channel_id is not None:
        if (
            verified_channel is not None
            and verified_channel.id == channel_id
            and verified_channel.store_id == store_id
        ):
            channel = verified_channel
        else:
            channel = db.scalar(
                select(Channel).where(
                    Channel.id == channel_id,
                    Channel.store_id == store_id,
                )
            )
        if channel is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Channel not found.",
            )

    if conversation_id is not None:
        if (
            verified_conversation is not None
            and verified_conversation.id == conversation_id
            and verified_conversation.store_id == store_id
        ):
            conversation = verified_conversation
        else:
            conversation = db.scalar(
                select(Conversation).where(
                    Conversation.id == conversation_id,
                    Conversation.store_id == store_id,
                )
            )
        if conversation is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Conversation not found.",
            )
        if conversation.customer_id != customer_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Conversation does not belong to the specified customer.",
            )
        if channel_id is not None and conversation.channel_id != channel_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Conversation does not belong to the specified channel.",
            )


def create_store_order(
    db: Session,
    payload: OrderCreate,
    *,
    commit: bool = True,
    handle_integrity_error: bool = True,
    verified_store: Store | None = None,
    verified_customer: Customer | None = None,
    verified_channel: Channel | None = None,
    verified_conversation: Conversation | None = None,
) -> Order:
    """Shared transactional order creation with server-side pricing and inventory locking."""
    try:
        if verified_store is None or verified_store.id != payload.store_id:
            get_store_or_404(db, payload.store_id)
        if (
            verified_customer is None
            or verified_customer.id != payload.customer_id
            or verified_customer.store_id != payload.store_id
        ):
            get_store_customer_or_404(db, payload.store_id, payload.customer_id)
        _validate_optional_store_links(
            db,
            store_id=payload.store_id,
            customer_id=payload.customer_id,
            channel_id=payload.channel_id,
            conversation_id=payload.conversation_id,
            verified_channel=verified_channel,
            verified_conversation=verified_conversation,
        )

        # Aggregate quantities per product_id while preserving input order for items.
        ordered_quantities: dict[uuid.UUID, int] = {}
        for item in payload.items:
            ordered_quantities[item.product_id] = (
                ordered_quantities.get(item.product_id, 0) + item.quantity
            )

        sorted_product_ids = sorted(ordered_quantities.keys())

        products = list(
            db.scalars(
                select(Product).where(
                    Product.store_id == payload.store_id,
                    Product.id.in_(sorted_product_ids),
                )
            ).all()
        )
        products_by_id = {product.id: product for product in products}

        if len(products_by_id) != len(sorted_product_ids):
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="One or more products were not found in this store.",
            )

        currencies: set[str] = set()
        for product_id in ordered_quantities:
            product = products_by_id[product_id]
            if not product.is_active:
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Product '{product.sku}' is inactive and cannot be ordered.",
                )
            currencies.add(product.currency)

        if len(currencies) != 1:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="All products in an order must share the same currency.",
            )
        order_currency = next(iter(currencies))

        # Lock inventory rows in deterministic sorted product_id order to prevent deadlocks.
        inventories = list(
            db.scalars(
                select(Inventory)
                .where(
                    Inventory.store_id == payload.store_id,
                    Inventory.product_id.in_(sorted_product_ids),
                )
                .order_by(Inventory.product_id.asc())
                .with_for_update()
            ).all()
        )
        inventories_by_product_id = {inv.product_id: inv for inv in inventories}

        total_amount = Decimal("0.00")
        order_items: list[OrderItem] = []

        for product_id, quantity in ordered_quantities.items():
            product = products_by_id[product_id]
            inventory = inventories_by_product_id.get(product_id)
            if inventory is None:
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Inventory record not found for product '{product.sku}'.",
                )
            if inventory.available_quantity < quantity:
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Insufficient stock for product '{product.sku}'.",
                )

            inventory.available_quantity -= quantity
            unit_price = product.price
            line_total = (unit_price * quantity).quantize(Decimal("0.01"))
            total_amount += line_total

            order_items.append(
                OrderItem(
                    store_id=payload.store_id,
                    product_id=product.id,
                    product_name=product.name,
                    sku=product.sku,
                    unit_price=unit_price,
                    quantity=quantity,
                    line_total=line_total,
                )
            )

        order_number = payload.order_number or _generate_order_number()
        if payload.order_number is not None:
            existing_order = db.scalar(
                select(Order.id).where(
                    Order.store_id == payload.store_id,
                    Order.order_number == order_number,
                )
            )
            if existing_order is not None:
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="An order with this order_number already exists in this store.",
                )

        order = Order(
            store_id=payload.store_id,
            customer_id=payload.customer_id,
            channel_id=payload.channel_id,
            conversation_id=payload.conversation_id,
            order_number=order_number,
            status="pending",
            total_amount=total_amount.quantize(Decimal("0.01")),
            currency=order_currency,
            notes=payload.notes,
            items=order_items,
        )
        db.add(order)
        if commit:
            db.commit()
        else:
            db.flush()
    except HTTPException:
        raise
    except IntegrityError as exc:
        db.rollback()
        if not handle_integrity_error:
            raise
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Order could not be created due to a conflicting order number or constraint.",
        ) from exc

    if commit:
        return _get_store_order_or_404(db, payload.store_id, order.id)
    return order


@router.post("", response_model=OrderResponse, status_code=status.HTTP_201_CREATED)
def create_order(
    payload: OrderCreate,
    store_id: uuid.UUID | None = Query(
        default=None,
        description="Optional store UUID; if provided, must match payload.store_id.",
    ),
    db: Session = Depends(get_db),
) -> Order:
    """Create a store-scoped order with server-side pricing and row-locked stock deduction."""
    if store_id is not None and store_id != payload.store_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cross-store order creation is forbidden.",
        )

    return create_store_order(db, payload, commit=True)


@router.get("", response_model=OrderListResponse)
def list_orders(
    store_id: uuid.UUID = Query(..., description="Store UUID scoping this query."),
    customer_id: uuid.UUID | None = Query(default=None),
    channel_id: uuid.UUID | None = Query(default=None),
    order_status: OrderStatus | None = Query(default=None, alias="status"),
    search: str | None = Query(
        default=None,
        min_length=1,
        max_length=64,
        description="Case-insensitive substring match against order_number.",
    ),
    page: int = Query(default=1, ge=1, description="1-based page number."),
    page_size: int = Query(default=20, ge=1, le=100, description="Items per page."),
    db: Session = Depends(get_db),
) -> OrderListResponse:
    """List paginated orders belonging to a store with optional filters."""
    get_store_or_404(db, store_id)

    filters = [Order.store_id == store_id]
    if customer_id is not None:
        filters.append(Order.customer_id == customer_id)
    if channel_id is not None:
        filters.append(Order.channel_id == channel_id)
    if order_status is not None:
        filters.append(Order.status == order_status)
    if search is not None and search.strip():
        escaped = escape_like(search.strip())
        filters.append(Order.order_number.ilike(f"%{escaped}%", escape="\\"))

    total = db.scalar(select(func.count()).select_from(Order).where(*filters)) or 0
    total_pages = math.ceil(total / page_size) if total > 0 else 0

    stmt = (
        select(Order)
        .options(selectinload(Order.items))
        .where(*filters)
        .order_by(Order.placed_at.desc(), Order.id.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items = list(db.scalars(stmt).all())

    return OrderListResponse(
        items=[OrderResponse.model_validate(item) for item in items],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get("/{order_id}", response_model=OrderResponse)
def get_order(
    order_id: uuid.UUID,
    store_id: uuid.UUID = Query(..., description="Store UUID scoping this query."),
    db: Session = Depends(get_db),
) -> Order:
    """Retrieve a single order belonging to the specified store."""
    return _get_store_order_or_404(db, store_id, order_id)


@router.get("/{order_id}/items", response_model=list[OrderItemResponse])
def get_order_items(
    order_id: uuid.UUID,
    store_id: uuid.UUID = Query(..., description="Store UUID scoping this query."),
    db: Session = Depends(get_db),
) -> list[OrderItem]:
    """Retrieve line items for a single order belonging to the specified store."""
    _get_store_order_or_404(db, store_id, order_id, load_items=False)
    stmt = (
        select(OrderItem)
        .where(
            OrderItem.store_id == store_id,
            OrderItem.order_id == order_id,
        )
        .order_by(OrderItem.created_at.asc(), OrderItem.id.asc())
    )
    return list(db.scalars(stmt).all())


@router.patch("/{order_id}", response_model=OrderResponse)
def update_order(
    order_id: uuid.UUID,
    payload: OrderUpdate,
    store_id: uuid.UUID = Query(..., description="Store UUID scoping this update."),
    db: Session = Depends(get_db),
) -> Order:
    """Update allowed order fields and status transitions, restoring stock once on cancellation."""
    try:
        order = _get_store_order_or_404(
            db,
            store_id,
            order_id,
            for_update=True,
            load_items=True,
        )

        if "notes" in payload.model_fields_set:
            order.notes = payload.notes

        if "status" in payload.model_fields_set and payload.status is not None:
            target_status = payload.status
            current_status = order.status

            if target_status == current_status:
                if current_status == "cancelled":
                    db.rollback()
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Order is already cancelled.",
                    )
            else:
                allowed_targets = ALLOWED_STATUS_TRANSITIONS.get(current_status, set())
                if target_status not in allowed_targets:
                    db.rollback()
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Cannot transition order status from '{current_status}' to '{target_status}'.",
                    )

                # Restore inventory exactly once when transitioning from an active pre-fulfillment state to cancelled.
                if target_status == "cancelled" and current_status in CANCELLABLE_STATUSES:
                    restore_quantities: dict[uuid.UUID, int] = {}
                    for item in order.items:
                        if item.product_id is not None:
                            restore_quantities[item.product_id] = (
                                restore_quantities.get(item.product_id, 0) + item.quantity
                            )

                    if restore_quantities:
                        sorted_product_ids = sorted(restore_quantities.keys())
                        inventories = list(
                            db.scalars(
                                select(Inventory)
                                .where(
                                    Inventory.store_id == store_id,
                                    Inventory.product_id.in_(sorted_product_ids),
                                )
                                .order_by(Inventory.product_id.asc())
                                .with_for_update()
                            ).all()
                        )
                        inventories_by_product_id = {
                            inv.product_id: inv for inv in inventories
                        }
                        for product_id in sorted_product_ids:
                            inv = inventories_by_product_id.get(product_id)
                            if inv is not None:
                                inv.available_quantity += restore_quantities[product_id]

                order.status = target_status

        db.commit()
    except HTTPException:
        raise
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Order update failed due to a database constraint.",
        ) from exc

    return _get_store_order_or_404(db, store_id, order.id)
