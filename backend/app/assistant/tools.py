"""Read-only database-backed business tools for Buyer and Seller assistants."""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.api.v1.deps import escape_like
from app.assistant.permissions import (
    AssistantNotFoundError,
    AssistantValidationError,
    authorize_tool_call,
)
from app.assistant.schemas import (
    AssistantContext,
    CheckStockInput,
    CheckStockOutput,
    CurrencySalesBreakdown,
    GetLowStockProductsInput,
    GetLowStockProductsOutput,
    GetSalesSummaryInput,
    GetSalesSummaryOutput,
    GetTodaysOrdersInput,
    GetTodaysOrdersOutput,
    LowStockProductItem,
    OrderSummaryItem,
    ProductSearchItem,
    SearchProductsInput,
    SearchProductsOutput,
    StockAvailabilityStatus,
    TrackedOrderItem,
    TrackOrderInput,
    TrackOrderOutput,
)
from app.models.inventory import Inventory
from app.models.order import Order
from app.models.product import Product
from app.models.store import Store

SUCCESSFUL_SALES_STATUSES: tuple[str, ...] = ("confirmed", "paid", "fulfilled")
EXCLUDED_SALES_STATUSES: tuple[str, ...] = ("pending", "cancelled", "refunded")


def _resolve_store(
    db: Session,
    context: AssistantContext,
    verified_store: Store | None = None,
) -> Store:
    if verified_store is not None and verified_store.id == context.store_id:
        return verified_store
    return _get_store(db, context)


def _get_store(db: Session, context: AssistantContext) -> Store:
    store = db.scalar(select(Store).where(Store.id == context.store_id))
    if store is None:
        raise AssistantNotFoundError("Store not found.")
    return store


def _resolve_store_timezone(store: Store) -> ZoneInfo:
    try:
        return ZoneInfo(store.timezone)
    except ZoneInfoNotFoundError as exc:
        raise AssistantValidationError(
            f"Store timezone '{store.timezone}' is invalid."
        ) from exc


def _derive_stock_status(
    available_quantity: int | None,
    low_stock_threshold: int | None,
) -> StockAvailabilityStatus:
    if available_quantity is None or low_stock_threshold is None:
        return "untracked"
    if available_quantity == 0:
        return "out_of_stock"
    if available_quantity <= low_stock_threshold:
        return "low_stock"
    return "in_stock"


def search_products(
    db: Session,
    context: AssistantContext,
    params: SearchProductsInput,
) -> SearchProductsOutput:
    """Buyer tool: search active products in the context store with stock summary."""
    authorize_tool_call(context, "search_products")
    _get_store(db, context)

    filters = [
        Product.store_id == context.store_id,
        Product.is_active.is_(True),
    ]
    if params.query is not None:
        escaped = escape_like(params.query)
        pattern = f"%{escaped}%"
        filters.append(
            or_(
                Product.name.ilike(pattern, escape="\\"),
                Product.category.ilike(pattern, escape="\\"),
            )
        )
    if params.category is not None:
        filters.append(func.lower(Product.category) == params.category.lower())
    if params.min_price is not None:
        filters.append(Product.price >= params.min_price)
    if params.max_price is not None:
        filters.append(Product.price <= params.max_price)

    total = db.scalar(select(func.count()).select_from(Product).where(*filters)) or 0

    stmt = (
        select(Product, Inventory)
        .outerjoin(
            Inventory,
            (Inventory.product_id == Product.id)
            & (Inventory.store_id == Product.store_id),
        )
        .where(*filters)
        .order_by(Product.name.asc(), Product.id.asc())
        .offset(params.offset)
        .limit(params.limit)
    )
    rows = db.execute(stmt).all()

    items: list[ProductSearchItem] = []
    for product, inventory in rows:
        avail = inventory.available_quantity if inventory is not None else None
        threshold = inventory.low_stock_threshold if inventory is not None else None
        items.append(
            ProductSearchItem(
                product_id=product.id,
                name=product.name,
                description=product.description,
                sku=product.sku,
                category=product.category,
                price=product.price,
                currency=product.currency,
                available_quantity=avail,
                stock_status=_derive_stock_status(avail, threshold),
            )
        )

    return SearchProductsOutput(
        store_id=context.store_id,
        total=total,
        limit=params.limit,
        offset=params.offset,
        items=items,
    )


def check_stock_with_product(
    db: Session,
    context: AssistantContext,
    params: CheckStockInput,
    *,
    verified_store: Store | None = None,
) -> tuple[Product, CheckStockOutput]:
    """Return both the store Product row and read-only CheckStockOutput in a single query."""
    authorize_tool_call(context, "check_stock_availability")
    _resolve_store(db, context, verified_store)

    row = db.execute(
        select(Product, Inventory)
        .outerjoin(
            Inventory,
            (Inventory.product_id == Product.id)
            & (Inventory.store_id == Product.store_id),
        )
        .where(
            Product.store_id == context.store_id,
            Product.id == params.product_id,
        )
    ).first()

    if row is None:
        raise AssistantNotFoundError("Product not found.")

    product, inventory = row
    if inventory is None:
        return product, CheckStockOutput(
            store_id=context.store_id,
            product_id=product.id,
            product_name=product.name,
            sku=product.sku,
            is_active=product.is_active,
            available_quantity=None,
            low_stock_threshold=None,
            is_low_stock=None,
            stock_status="untracked",
        )

    avail = inventory.available_quantity
    threshold = inventory.low_stock_threshold
    return product, CheckStockOutput(
        store_id=context.store_id,
        product_id=product.id,
        product_name=product.name,
        sku=product.sku,
        is_active=product.is_active,
        available_quantity=avail,
        low_stock_threshold=threshold,
        is_low_stock=avail <= threshold,
        stock_status=_derive_stock_status(avail, threshold),
    )


def check_stock_availability(
    db: Session,
    context: AssistantContext,
    params: CheckStockInput,
) -> CheckStockOutput:
    """Buyer tool: check read-only stock availability for a store product."""
    _, output = check_stock_with_product(db, context, params)
    return output


def track_order(
    db: Session,
    context: AssistantContext,
    params: TrackOrderInput,
    *,
    verified_store: Store | None = None,
) -> TrackOrderOutput:
    """Buyer tool: track an order verified against both store_id and customer_id."""
    authorize_tool_call(context, "track_order", require_customer=True)
    _resolve_store(db, context, verified_store)

    filters = [
        Order.store_id == context.store_id,
        Order.customer_id == context.customer_id,
    ]
    if params.order_id is not None:
        filters.append(Order.id == params.order_id)
    if params.order_number is not None:
        filters.append(Order.order_number == params.order_number)

    order = db.scalar(
        select(Order)
        .options(selectinload(Order.items))
        .where(*filters)
    )
    if order is None:
        raise AssistantNotFoundError("Order not found.")

    return TrackOrderOutput(
        store_id=context.store_id,
        order_id=order.id,
        order_number=order.order_number,
        status=order.status,  # type: ignore[arg-type]
        placed_at=order.placed_at,
        total_amount=order.total_amount,
        currency=order.currency,
        items=[
            TrackedOrderItem(
                product_id=item.product_id,
                product_name=item.product_name,
                sku=item.sku,
                unit_price=item.unit_price,
                quantity=item.quantity,
                line_total=item.line_total,
            )
            for item in order.items
        ],
    )


def get_todays_orders(
    db: Session,
    context: AssistantContext,
    params: GetTodaysOrdersInput,
) -> GetTodaysOrdersOutput:
    """Seller tool: retrieve store orders for today's store-local calendar day."""
    authorize_tool_call(context, "get_todays_orders")
    store = _get_store(db, context)
    tz = _resolve_store_timezone(store)

    local_now = datetime.now(timezone.utc).astimezone(tz)
    local_today = local_now.date()
    start_local = datetime.combine(local_today, time.min, tzinfo=tz)
    end_local = start_local + timedelta(days=1)

    start_utc = start_local.astimezone(timezone.utc)
    end_utc = end_local.astimezone(timezone.utc)

    filters = [
        Order.store_id == context.store_id,
        Order.placed_at >= start_utc,
        Order.placed_at < end_utc,
    ]
    if params.status is not None:
        filters.append(Order.status == params.status)

    total_orders = db.scalar(select(func.count()).select_from(Order).where(*filters)) or 0

    orders = list(
        db.scalars(
            select(Order)
            .options(selectinload(Order.items))
            .where(*filters)
            .order_by(Order.placed_at.desc(), Order.id.asc())
            .limit(params.limit)
        ).all()
    )

    return GetTodaysOrdersOutput(
        store_id=context.store_id,
        store_timezone=store.timezone,
        local_date=local_today,
        total_orders=total_orders,
        orders=[
            OrderSummaryItem(
                order_id=order.id,
                order_number=order.order_number,
                customer_id=order.customer_id,
                status=order.status,  # type: ignore[arg-type]
                total_amount=order.total_amount,
                currency=order.currency,
                item_count=sum(item.quantity for item in order.items),
                placed_at=order.placed_at,
            )
            for order in orders
        ],
    )


def get_sales_summary(
    db: Session,
    context: AssistantContext,
    params: GetSalesSummaryInput,
) -> GetSalesSummaryOutput:
    """Seller tool: compute store sales metrics excluding cancelled/refunded/pending orders."""
    authorize_tool_call(context, "get_sales_summary")
    store = _get_store(db, context)
    tz = _resolve_store_timezone(store)

    filters = [Order.store_id == context.store_id]
    if params.start_date is not None:
        start_utc = datetime.combine(params.start_date, time.min, tzinfo=tz).astimezone(
            timezone.utc
        )
        filters.append(Order.placed_at >= start_utc)
    if params.end_date is not None:
        end_exclusive = datetime.combine(
            params.end_date + timedelta(days=1), time.min, tzinfo=tz
        ).astimezone(timezone.utc)
        filters.append(Order.placed_at < end_exclusive)

    counts_row = db.execute(
        select(
            func.count(Order.id),
            func.coalesce(
                func.sum(
                    case((Order.status.in_(SUCCESSFUL_SALES_STATUSES), 1), else_=0)
                ),
                0,
            ),
            func.coalesce(
                func.sum(case((Order.status == "pending", 1), else_=0)),
                0,
            ),
            func.coalesce(
                func.sum(
                    case((Order.status.in_(("cancelled", "refunded")), 1), else_=0)
                ),
                0,
            ),
        ).where(*filters)
    ).one()

    sales_rows = db.execute(
        select(
            Order.currency,
            func.count(Order.id),
            func.coalesce(func.sum(Order.total_amount), Decimal("0.00")),
        )
        .where(*filters, Order.status.in_(SUCCESSFUL_SALES_STATUSES))
        .group_by(Order.currency)
        .order_by(Order.currency.asc())
    ).all()

    return GetSalesSummaryOutput(
        store_id=context.store_id,
        store_timezone=store.timezone,
        start_date=params.start_date,
        end_date=params.end_date,
        counted_statuses=list(SUCCESSFUL_SALES_STATUSES),
        excluded_statuses=list(EXCLUDED_SALES_STATUSES),
        total_orders_matched=int(counts_row[0] or 0),
        successful_order_count=int(counts_row[1] or 0),
        pending_order_count=int(counts_row[2] or 0),
        cancelled_or_refunded_count=int(counts_row[3] or 0),
        sales_by_currency=[
            CurrencySalesBreakdown(
                currency=currency,
                order_count=int(order_count),
                total_sales=Decimal(total_sales).quantize(Decimal("0.01")),
            )
            for currency, order_count, total_sales in sales_rows
        ],
    )


def get_low_stock_products(
    db: Session,
    context: AssistantContext,
    params: GetLowStockProductsInput,
) -> GetLowStockProductsOutput:
    """Seller tool: list products at or below their configured low-stock threshold."""
    authorize_tool_call(context, "get_low_stock_products")
    _get_store(db, context)

    filters = [
        Inventory.store_id == context.store_id,
        Product.store_id == context.store_id,
        Inventory.available_quantity <= Inventory.low_stock_threshold,
    ]
    if not params.include_inactive:
        filters.append(Product.is_active.is_(True))

    total = (
        db.scalar(
            select(func.count())
            .select_from(Inventory)
            .join(
                Product,
                (Product.id == Inventory.product_id)
                & (Product.store_id == Inventory.store_id),
            )
            .where(*filters)
        )
        or 0
    )

    rows = db.execute(
        select(Product, Inventory)
        .join(
            Inventory,
            (Inventory.product_id == Product.id)
            & (Inventory.store_id == Product.store_id),
        )
        .where(*filters)
        .order_by(Inventory.available_quantity.asc(), Product.name.asc())
        .limit(params.limit)
    ).all()

    items: list[LowStockProductItem] = []
    for product, inventory in rows:
        status_label = (
            "out_of_stock" if inventory.available_quantity == 0 else "low_stock"
        )
        items.append(
            LowStockProductItem(
                product_id=product.id,
                name=product.name,
                sku=product.sku,
                is_active=product.is_active,
                available_quantity=inventory.available_quantity,
                low_stock_threshold=inventory.low_stock_threshold,
                stock_status=status_label,
            )
        )

    return GetLowStockProductsOutput(
        store_id=context.store_id,
        total=total,
        items=items,
    )
