"""Integration tests for Step 6A AI Assistant business tools against PostgreSQL."""

from __future__ import annotations

import uuid
from collections.abc import Generator
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.assistant import (
    TOOL_REGISTRY,
    AssistantContext,
    AssistantNotFoundError,
    AssistantPermissionError,
    AssistantValidationError,
    CheckStockInput,
    GetLowStockProductsInput,
    GetSalesSummaryInput,
    GetTodaysOrdersInput,
    SearchProductsInput,
    TrackOrderInput,
    check_stock_availability,
    execute_tool,
    get_allowed_tools_for_role,
    get_low_stock_products,
    get_sales_summary,
    get_todays_orders,
    list_tools_for_role,
    search_products,
    track_order,
)
from app.db import get_engine
from app.models.customer import Customer
from app.models.inventory import Inventory
from app.models.order import Order
from app.models.order_item import OrderItem
from app.models.product import Product
from app.models.seller import Seller
from app.models.store import Store


@pytest.fixture(scope="module")
def db_session() -> Generator[Session, None, None]:
    engine = get_engine()
    with Session(bind=engine, expire_on_commit=False) as session:
        yield session


@pytest.fixture(scope="module")
def assistant_fixture() -> Generator[dict[str, uuid.UUID | str], None, None]:
    """Seed two isolated stores with products, inventory, customers, and orders."""
    engine = get_engine()
    suffix = uuid.uuid4().hex[:10]

    with Session(bind=engine, expire_on_commit=False) as db:
        seller = Seller(
            name=f"Asst Seller {suffix}",
            email=f"asst-seller-{suffix}@kartai.local",
            status="active",
        )
        db.add(seller)
        db.flush()

        store_a = Store(
            seller_id=seller.id,
            name=f"Asst Store A {suffix}",
            slug=f"asst-store-a-{suffix}",
            default_currency="INR",
            timezone="Asia/Kolkata",
        )
        store_b = Store(
            seller_id=seller.id,
            name=f"Asst Store B {suffix}",
            slug=f"asst-store-b-{suffix}",
            default_currency="INR",
            timezone="UTC",
        )
        store_empty = Store(
            seller_id=seller.id,
            name=f"Asst Store Empty {suffix}",
            slug=f"asst-store-empty-{suffix}",
            default_currency="INR",
            timezone="Asia/Kolkata",
        )
        db.add_all([store_a, store_b, store_empty])
        db.flush()

        cust_a1 = Customer(
            store_id=store_a.id,
            name="Buyer One",
            phone=f"+919700{suffix[:6]}1",
        )
        cust_a2 = Customer(
            store_id=store_a.id,
            name="Buyer Two",
            phone=f"+919700{suffix[:6]}2",
        )
        cust_b1 = Customer(
            store_id=store_b.id,
            name="Store B Buyer",
            phone=f"+919700{suffix[:6]}3",
        )
        db.add_all([cust_a1, cust_a2, cust_b1])
        db.flush()

        prod_a_kurta = Product(
            store_id=store_a.id,
            name="Handloom Cotton Kurta",
            description="Summer cotton kurta",
            sku=f"AST-KURTA-{suffix}",
            category="Apparel",
            price=Decimal("1200.00"),
            currency="INR",
            is_active=True,
        )
        prod_a_scarf = Product(
            store_id=store_a.id,
            name="Indigo Block Scarf",
            description="Artisan dyed scarf",
            sku=f"AST-SCARF-{suffix}",
            category="Accessories",
            price=Decimal("450.00"),
            currency="INR",
            is_active=True,
        )
        prod_a_inactive = Product(
            store_id=store_a.id,
            name="Discontinued Kurta",
            description="Old season stock",
            sku=f"AST-OLD-{suffix}",
            category="Apparel",
            price=Decimal("900.00"),
            currency="INR",
            is_active=False,
        )
        prod_a_untracked = Product(
            store_id=store_a.id,
            name="Made to Order Shawl",
            description="No inventory row",
            sku=f"AST-MTO-{suffix}",
            category="Accessories",
            price=Decimal("2500.00"),
            currency="INR",
            is_active=True,
        )
        prod_b_mug = Product(
            store_id=store_b.id,
            name="Store B Ceramic Mug",
            sku=f"AST-BMUG-{suffix}",
            category="Homeware",
            price=Decimal("600.00"),
            currency="INR",
            is_active=True,
        )
        db.add_all(
            [prod_a_kurta, prod_a_scarf, prod_a_inactive, prod_a_untracked, prod_b_mug]
        )
        db.flush()

        inv_kurta = Inventory(
            store_id=store_a.id,
            product_id=prod_a_kurta.id,
            available_quantity=15,
            low_stock_threshold=5,
        )
        inv_scarf = Inventory(
            store_id=store_a.id,
            product_id=prod_a_scarf.id,
            available_quantity=3,
            low_stock_threshold=5,
        )
        inv_inactive = Inventory(
            store_id=store_a.id,
            product_id=prod_a_inactive.id,
            available_quantity=0,
            low_stock_threshold=5,
        )
        inv_b_mug = Inventory(
            store_id=store_b.id,
            product_id=prod_b_mug.id,
            available_quantity=1,
            low_stock_threshold=4,
        )
        db.add_all([inv_kurta, inv_scarf, inv_inactive, inv_b_mug])
        db.flush()

        ist = ZoneInfo("Asia/Kolkata")
        now_ist = datetime.now(timezone.utc).astimezone(ist)
        today_noon_utc = now_ist.replace(
            hour=12, minute=0, second=0, microsecond=0
        ).astimezone(timezone.utc)
        # If local time is very close to midnight, ensure timestamp stays inside today's IST date
        if today_noon_utc.astimezone(ist).date() != now_ist.date():
            today_noon_utc = now_ist.astimezone(timezone.utc)
        two_days_ago_utc = today_noon_utc - timedelta(days=2)

        order_paid_today = Order(
            store_id=store_a.id,
            customer_id=cust_a1.id,
            order_number=f"ORD-PAID-{suffix}",
            status="paid",
            total_amount=Decimal("1650.00"),
            currency="INR",
            placed_at=today_noon_utc,
            items=[
                OrderItem(
                    store_id=store_a.id,
                    product_id=prod_a_kurta.id,
                    product_name=prod_a_kurta.name,
                    sku=prod_a_kurta.sku,
                    unit_price=Decimal("1200.00"),
                    quantity=1,
                    line_total=Decimal("1200.00"),
                ),
                OrderItem(
                    store_id=store_a.id,
                    product_id=prod_a_scarf.id,
                    product_name=prod_a_scarf.name,
                    sku=prod_a_scarf.sku,
                    unit_price=Decimal("450.00"),
                    quantity=1,
                    line_total=Decimal("450.00"),
                ),
            ],
        )
        order_confirmed_old = Order(
            store_id=store_a.id,
            customer_id=cust_a2.id,
            order_number=f"ORD-CONF-{suffix}",
            status="confirmed",
            total_amount=Decimal("1200.00"),
            currency="INR",
            placed_at=two_days_ago_utc,
            items=[
                OrderItem(
                    store_id=store_a.id,
                    product_id=prod_a_kurta.id,
                    product_name=prod_a_kurta.name,
                    sku=prod_a_kurta.sku,
                    unit_price=Decimal("1200.00"),
                    quantity=1,
                    line_total=Decimal("1200.00"),
                ),
            ],
        )
        order_pending_today = Order(
            store_id=store_a.id,
            customer_id=cust_a1.id,
            order_number=f"ORD-PEND-{suffix}",
            status="pending",
            total_amount=Decimal("450.00"),
            currency="INR",
            placed_at=today_noon_utc,
            items=[
                OrderItem(
                    store_id=store_a.id,
                    product_id=prod_a_scarf.id,
                    product_name=prod_a_scarf.name,
                    sku=prod_a_scarf.sku,
                    unit_price=Decimal("450.00"),
                    quantity=1,
                    line_total=Decimal("450.00"),
                ),
            ],
        )
        order_cancelled_today = Order(
            store_id=store_a.id,
            customer_id=cust_a1.id,
            order_number=f"ORD-CANC-{suffix}",
            status="cancelled",
            total_amount=Decimal("2400.00"),
            currency="INR",
            placed_at=today_noon_utc,
            items=[
                OrderItem(
                    store_id=store_a.id,
                    product_id=prod_a_kurta.id,
                    product_name=prod_a_kurta.name,
                    sku=prod_a_kurta.sku,
                    unit_price=Decimal("1200.00"),
                    quantity=2,
                    line_total=Decimal("2400.00"),
                ),
            ],
        )
        order_refunded_old = Order(
            store_id=store_a.id,
            customer_id=cust_a2.id,
            order_number=f"ORD-REF-{suffix}",
            status="refunded",
            total_amount=Decimal("1200.00"),
            currency="INR",
            placed_at=two_days_ago_utc,
            items=[
                OrderItem(
                    store_id=store_a.id,
                    product_id=prod_a_kurta.id,
                    product_name=prod_a_kurta.name,
                    sku=prod_a_kurta.sku,
                    unit_price=Decimal("1200.00"),
                    quantity=1,
                    line_total=Decimal("1200.00"),
                ),
            ],
        )
        order_store_b = Order(
            store_id=store_b.id,
            customer_id=cust_b1.id,
            order_number=f"ORD-STB-{suffix}",
            status="fulfilled",
            total_amount=Decimal("600.00"),
            currency="INR",
            placed_at=today_noon_utc,
            items=[
                OrderItem(
                    store_id=store_b.id,
                    product_id=prod_b_mug.id,
                    product_name=prod_b_mug.name,
                    sku=prod_b_mug.sku,
                    unit_price=Decimal("600.00"),
                    quantity=1,
                    line_total=Decimal("600.00"),
                ),
            ],
        )
        db.add_all(
            [
                order_paid_today,
                order_confirmed_old,
                order_pending_today,
                order_cancelled_today,
                order_refunded_old,
                order_store_b,
            ]
        )
        db.commit()

        data: dict[str, uuid.UUID | str] = {
            "seller_id": seller.id,
            "store_a": store_a.id,
            "store_b": store_b.id,
            "store_empty": store_empty.id,
            "cust_a1": cust_a1.id,
            "cust_a2": cust_a2.id,
            "cust_b1": cust_b1.id,
            "prod_a_kurta": prod_a_kurta.id,
            "prod_a_scarf": prod_a_scarf.id,
            "prod_a_inactive": prod_a_inactive.id,
            "prod_a_untracked": prod_a_untracked.id,
            "prod_b_mug": prod_b_mug.id,
            "order_paid_today": order_paid_today.id,
            "order_paid_number": order_paid_today.order_number,
            "order_confirmed_old": order_confirmed_old.id,
            "order_store_b": order_store_b.id,
        }

    try:
        yield data
    finally:
        store_ids = [data["store_a"], data["store_b"], data["store_empty"]]
        with Session(bind=engine) as db:
            db.execute(delete(OrderItem).where(OrderItem.store_id.in_(store_ids)))
            db.execute(delete(Order).where(Order.store_id.in_(store_ids)))
            db.execute(delete(Inventory).where(Inventory.store_id.in_(store_ids)))
            db.execute(delete(Product).where(Product.store_id.in_(store_ids)))
            db.execute(delete(Customer).where(Customer.store_id.in_(store_ids)))
            db.execute(delete(Store).where(Store.id.in_(store_ids)))
            db.execute(delete(Seller).where(Seller.id == data["seller_id"]))
            db.commit()


def test_buyer_product_search_filters_and_inactive_exclusion(
    db_session: Session,
    assistant_fixture: dict[str, uuid.UUID | str],
) -> None:
    store_a = assistant_fixture["store_a"]
    assert isinstance(store_a, uuid.UUID)
    ctx = AssistantContext(store_id=store_a, role="buyer")

    # Keyword "Kurta" must return active kurta and exclude "Discontinued Kurta"
    res = search_products(db_session, ctx, SearchProductsInput(query="kurta"))
    assert res.total == 1
    assert len(res.items) == 1
    assert res.items[0].product_id == assistant_fixture["prod_a_kurta"]
    assert res.items[0].available_quantity == 15
    assert res.items[0].stock_status == "in_stock"

    # Price filters: 400..1000 finds Indigo Block Scarf (450.00), excludes Kurta (1200.00) & Shawl (2500.00)
    priced = search_products(
        db_session,
        ctx,
        SearchProductsInput(min_price=Decimal("400.00"), max_price=Decimal("1000.00")),
    )
    assert priced.total == 1
    assert priced.items[0].product_id == assistant_fixture["prod_a_scarf"]
    assert priced.items[0].stock_status == "low_stock"

    # Store B product never leaks into Store A search
    cross = search_products(db_session, ctx, SearchProductsInput(query="Ceramic Mug"))
    assert cross.total == 0
    assert cross.items == []


def test_buyer_stock_availability_and_cross_store_isolation(
    db_session: Session,
    assistant_fixture: dict[str, uuid.UUID | str],
) -> None:
    store_a = assistant_fixture["store_a"]
    prod_kurta = assistant_fixture["prod_a_kurta"]
    prod_untracked = assistant_fixture["prod_a_untracked"]
    prod_b_mug = assistant_fixture["prod_b_mug"]
    assert isinstance(store_a, uuid.UUID)
    assert isinstance(prod_kurta, uuid.UUID)
    assert isinstance(prod_untracked, uuid.UUID)
    assert isinstance(prod_b_mug, uuid.UUID)

    ctx = AssistantContext(store_id=store_a, role="buyer")
    stock = check_stock_availability(db_session, ctx, CheckStockInput(product_id=prod_kurta))
    assert stock.available_quantity == 15
    assert stock.stock_status == "in_stock"
    assert stock.is_low_stock is False

    # Read-only check did not mutate inventory
    row = db_session.scalar(select(Inventory).where(Inventory.product_id == prod_kurta))
    assert row is not None and row.available_quantity == 15

    untracked = check_stock_availability(
        db_session, ctx, CheckStockInput(product_id=prod_untracked)
    )
    assert untracked.available_quantity is None
    assert untracked.stock_status == "untracked"

    # Cross-store product inventory check is rejected
    with pytest.raises(AssistantNotFoundError):
        check_stock_availability(db_session, ctx, CheckStockInput(product_id=prod_b_mug))


def test_buyer_order_tracking_and_customer_store_isolation(
    db_session: Session,
    assistant_fixture: dict[str, uuid.UUID | str],
) -> None:
    store_a = assistant_fixture["store_a"]
    cust_a1 = assistant_fixture["cust_a1"]
    cust_a2 = assistant_fixture["cust_a2"]
    order_paid_id = assistant_fixture["order_paid_today"]
    order_paid_number = assistant_fixture["order_paid_number"]
    order_confirmed_old = assistant_fixture["order_confirmed_old"]
    order_store_b = assistant_fixture["order_store_b"]
    assert isinstance(store_a, uuid.UUID)
    assert isinstance(cust_a1, uuid.UUID)
    assert isinstance(cust_a2, uuid.UUID)
    assert isinstance(order_paid_id, uuid.UUID)
    assert isinstance(order_paid_number, str)
    assert isinstance(order_confirmed_old, uuid.UUID)
    assert isinstance(order_store_b, uuid.UUID)

    ctx_a1 = AssistantContext(store_id=store_a, role="buyer", customer_id=cust_a1)
    tracked_by_id = track_order(db_session, ctx_a1, TrackOrderInput(order_id=order_paid_id))
    assert tracked_by_id.order_number == order_paid_number
    assert tracked_by_id.status == "paid"
    assert tracked_by_id.total_amount == Decimal("1650.00")
    assert len(tracked_by_id.items) == 2

    tracked_by_num = track_order(
        db_session, ctx_a1, TrackOrderInput(order_number=order_paid_number)
    )
    assert tracked_by_num.order_id == order_paid_id

    # Buyer A1 cannot track Buyer A2's order in the same store
    with pytest.raises(AssistantNotFoundError):
        track_order(db_session, ctx_a1, TrackOrderInput(order_id=order_confirmed_old))

    # Buyer A1 cannot track Store B's order
    with pytest.raises(AssistantNotFoundError):
        track_order(db_session, ctx_a1, TrackOrderInput(order_id=order_store_b))

    # Missing customer_id in buyer context is rejected by permissions
    ctx_no_cust = AssistantContext(store_id=store_a, role="buyer")
    with pytest.raises(AssistantPermissionError):
        track_order(db_session, ctx_no_cust, TrackOrderInput(order_id=order_paid_id))


def test_seller_todays_orders_sales_summary_and_low_stock(
    db_session: Session,
    assistant_fixture: dict[str, uuid.UUID | str],
) -> None:
    store_a = assistant_fixture["store_a"]
    store_empty = assistant_fixture["store_empty"]
    assert isinstance(store_a, uuid.UUID)
    assert isinstance(store_empty, uuid.UUID)

    ctx = AssistantContext(store_id=store_a, role="seller")

    # Today's orders in Store A: paid_today, pending_today, cancelled_today (3 orders), excludes 2 old orders & Store B
    todays = get_todays_orders(db_session, ctx, GetTodaysOrdersInput())
    assert todays.store_timezone == "Asia/Kolkata"
    assert todays.total_orders == 3
    returned_ids = {o.order_id for o in todays.orders}
    assert assistant_fixture["order_paid_today"] in returned_ids
    assert assistant_fixture["order_confirmed_old"] not in returned_ids
    assert assistant_fixture["order_store_b"] not in returned_ids

    # Sales summary: counts paid_today (1650.00) + confirmed_old (1200.00) = 2850.00; excludes pending/cancelled/refunded
    sales = get_sales_summary(db_session, ctx, GetSalesSummaryInput())
    assert sales.counted_statuses == ["confirmed", "paid", "fulfilled"]
    assert sales.total_orders_matched == 5
    assert sales.successful_order_count == 2
    assert sales.pending_order_count == 1
    assert sales.cancelled_or_refunded_count == 2
    assert len(sales.sales_by_currency) == 1
    assert sales.sales_by_currency[0].currency == "INR"
    assert sales.sales_by_currency[0].total_sales == Decimal("2850.00")

    # Low-stock products: Indigo Block Scarf (3 <= 5); excludes Discontinued Kurta (inactive) unless requested
    low_stock = get_low_stock_products(db_session, ctx, GetLowStockProductsInput())
    assert low_stock.total == 1
    assert low_stock.items[0].product_id == assistant_fixture["prod_a_scarf"]
    assert low_stock.items[0].available_quantity == 3
    assert low_stock.items[0].low_stock_threshold == 5
    assert low_stock.items[0].stock_status == "low_stock"

    low_with_inactive = get_low_stock_products(
        db_session, ctx, GetLowStockProductsInput(include_inactive=True)
    )
    assert low_with_inactive.total == 2

    # Empty store returns clean zero results
    empty_ctx = AssistantContext(store_id=store_empty, role="seller")
    assert get_todays_orders(db_session, empty_ctx, GetTodaysOrdersInput()).total_orders == 0
    empty_sales = get_sales_summary(db_session, empty_ctx, GetSalesSummaryInput())
    assert empty_sales.successful_order_count == 0
    assert empty_sales.sales_by_currency == []
    assert get_low_stock_products(db_session, empty_ctx, GetLowStockProductsInput()).total == 0


def test_role_permissions_registry_and_validation_guards(
    db_session: Session,
    assistant_fixture: dict[str, uuid.UUID | str],
) -> None:
    store_a = assistant_fixture["store_a"]
    store_b = assistant_fixture["store_b"]
    assert isinstance(store_a, uuid.UUID)
    assert isinstance(store_b, uuid.UUID)

    assert set(TOOL_REGISTRY.keys()) == {
        "search_products",
        "check_stock_availability",
        "track_order",
        "get_todays_orders",
        "get_sales_summary",
        "get_low_stock_products",
    }
    assert len(list_tools_for_role("buyer")) == 3
    assert len(list_tools_for_role("seller")) == 3
    assert get_allowed_tools_for_role("buyer") == [
        "check_stock_availability",
        "search_products",
        "track_order",
    ]
    assert "parameters" in TOOL_REGISTRY["search_products"].to_json_schema()

    buyer_ctx = AssistantContext(store_id=store_a, role="buyer")
    seller_ctx = AssistantContext(store_id=store_a, role="seller")

    # Buyer cannot invoke seller tools
    for seller_tool in ("get_todays_orders", "get_sales_summary", "get_low_stock_products"):
        with pytest.raises(AssistantPermissionError):
            execute_tool(db_session, buyer_ctx, seller_tool, {})

    # Seller cannot invoke buyer tools
    for buyer_tool in ("search_products", "check_stock_availability", "track_order"):
        with pytest.raises(AssistantPermissionError):
            execute_tool(db_session, seller_ctx, buyer_tool, {})

    # Untrusted LLM arguments trying to inject store_id or role are rejected
    with pytest.raises(AssistantValidationError):
        execute_tool(
            db_session,
            buyer_ctx,
            "search_products",
            {"store_id": str(store_b), "query": "Mug"},
        )

    # Invalid input validations
    with pytest.raises(AssistantValidationError):
        execute_tool(
            db_session,
            buyer_ctx,
            "search_products",
            {"min_price": "500.00", "max_price": "100.00"},
        )

    with pytest.raises(AssistantValidationError):
        execute_tool(
            db_session,
            AssistantContext(store_id=store_a, role="buyer", customer_id=assistant_fixture["cust_a1"]),  # type: ignore[arg-type]
            "track_order",
            {},
        )

    with pytest.raises(AssistantNotFoundError):
        execute_tool(db_session, buyer_ctx, "nonexistent_tool", {})
