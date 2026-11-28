"""Integration tests for Order Management API against PostgreSQL."""

from __future__ import annotations

import uuid
from collections.abc import Generator
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db import get_engine
from app.main import app
from app.models.channel import Channel
from app.models.conversation import Conversation
from app.models.customer import Customer
from app.models.inventory import Inventory
from app.models.order import Order
from app.models.order_item import OrderItem
from app.models.product import Product
from app.models.seller import Seller
from app.models.store import Store


@pytest.fixture(scope="module")
def client() -> Generator[TestClient, None, None]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="module")
def test_env() -> Generator[dict[str, uuid.UUID], None, None]:
    """Create isolated test seller, stores, channels, customers, products, and inventory."""
    engine = get_engine()
    suffix = uuid.uuid4().hex[:10]

    with Session(bind=engine, expire_on_commit=False) as db:
        seller = Seller(
            name=f"Order Seller {suffix}",
            email=f"order-seller-{suffix}@kartai.local",
            status="active",
        )
        db.add(seller)
        db.flush()

        store_a = Store(
            seller_id=seller.id,
            name=f"Order Store A {suffix}",
            slug=f"order-store-a-{suffix}",
            default_currency="INR",
        )
        store_b = Store(
            seller_id=seller.id,
            name=f"Order Store B {suffix}",
            slug=f"order-store-b-{suffix}",
            default_currency="INR",
        )
        db.add_all([store_a, store_b])
        db.flush()

        channel_a = Channel(
            store_id=store_a.id,
            provider="whatsapp",
            external_account_id=f"waba-{suffix}",
            display_name="Store A WhatsApp",
            status="connected",
        )
        db.add(channel_a)
        db.flush()

        cust_a = Customer(
            store_id=store_a.id,
            name="Order Customer A",
            phone=f"+919800{suffix[:6]}1",
            email=f"cust-a-{suffix}@example.com",
        )
        cust_b = Customer(
            store_id=store_b.id,
            name="Order Customer B",
            phone=f"+919800{suffix[:6]}2",
            email=f"cust-b-{suffix}@example.com",
        )
        db.add_all([cust_a, cust_b])
        db.flush()

        conv_a = Conversation(
            store_id=store_a.id,
            channel_id=channel_a.id,
            customer_id=cust_a.id,
            platform="whatsapp",
            status="open",
        )
        db.add(conv_a)
        db.flush()

        prod_a1 = Product(
            store_id=store_a.id,
            name="Silk Stole",
            sku=f"ORD-A1-{suffix}",
            category="Accessories",
            price=Decimal("1000.00"),
            currency="INR",
            is_active=True,
        )
        prod_a2 = Product(
            store_id=store_a.id,
            name="Leather Wallet",
            sku=f"ORD-A2-{suffix}",
            category="Accessories",
            price=Decimal("550.50"),
            currency="INR",
            is_active=True,
        )
        prod_a_inactive = Product(
            store_id=store_a.id,
            name="Archived Scarf",
            sku=f"ORD-INA-{suffix}",
            category="Accessories",
            price=Decimal("300.00"),
            currency="INR",
            is_active=False,
        )
        prod_b1 = Product(
            store_id=store_b.id,
            name="Store B Candle",
            sku=f"ORD-B1-{suffix}",
            category="Homeware",
            price=Decimal("400.00"),
            currency="INR",
            is_active=True,
        )
        db.add_all([prod_a1, prod_a2, prod_a_inactive, prod_b1])
        db.flush()

        inv_a1 = Inventory(
            store_id=store_a.id,
            product_id=prod_a1.id,
            available_quantity=20,
            low_stock_threshold=5,
        )
        inv_a2 = Inventory(
            store_id=store_a.id,
            product_id=prod_a2.id,
            available_quantity=5,
            low_stock_threshold=2,
        )
        inv_inactive = Inventory(
            store_id=store_a.id,
            product_id=prod_a_inactive.id,
            available_quantity=10,
            low_stock_threshold=2,
        )
        inv_b1 = Inventory(
            store_id=store_b.id,
            product_id=prod_b1.id,
            available_quantity=15,
            low_stock_threshold=3,
        )
        db.add_all([inv_a1, inv_a2, inv_inactive, inv_b1])
        db.commit()

        data = {
            "seller_id": seller.id,
            "store_a": store_a.id,
            "store_b": store_b.id,
            "channel_a": channel_a.id,
            "conv_a": conv_a.id,
            "cust_a": cust_a.id,
            "cust_b": cust_b.id,
            "prod_a1": prod_a1.id,
            "prod_a2": prod_a2.id,
            "prod_a_inactive": prod_a_inactive.id,
            "prod_b1": prod_b1.id,
        }

    try:
        yield data
    finally:
        store_ids = [data["store_a"], data["store_b"]]
        with Session(bind=engine) as db:
            db.execute(delete(OrderItem).where(OrderItem.store_id.in_(store_ids)))
            db.execute(delete(Order).where(Order.store_id.in_(store_ids)))
            db.execute(delete(Conversation).where(Conversation.store_id.in_(store_ids)))
            db.execute(delete(Inventory).where(Inventory.store_id.in_(store_ids)))
            db.execute(delete(Product).where(Product.store_id.in_(store_ids)))
            db.execute(delete(Channel).where(Channel.store_id.in_(store_ids)))
            db.execute(delete(Customer).where(Customer.store_id.in_(store_ids)))
            db.execute(delete(Store).where(Store.id.in_(store_ids)))
            db.execute(delete(Seller).where(Seller.id == data["seller_id"]))
            db.commit()


def test_create_multi_item_order_server_pricing_and_stock_deduction(
    client: TestClient,
    test_env: dict[str, uuid.UUID],
) -> None:
    store_a = str(test_env["store_a"])
    cust_a = str(test_env["cust_a"])
    channel_a = str(test_env["channel_a"])
    conv_a = str(test_env["conv_a"])
    prod_a1 = str(test_env["prod_a1"])
    prod_a2 = str(test_env["prod_a2"])

    # Send spoofed price/total fields to verify server ignores them and computes from DB
    response = client.post(
        "/api/v1/orders",
        json={
            "store_id": store_a,
            "customer_id": cust_a,
            "channel_id": channel_a,
            "conversation_id": conv_a,
            "notes": "Gift wrap requested",
            "total_amount": "0.01",
            "items": [
                {"product_id": prod_a1, "quantity": 2, "unit_price": "1.00"},
                {"product_id": prod_a2, "quantity": 1, "unit_price": "1.00"},
            ],
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["store_id"] == store_a
    assert body["customer_id"] == cust_a
    assert body["channel_id"] == channel_a
    assert body["conversation_id"] == conv_a
    assert body["status"] == "pending"
    assert body["currency"] == "INR"
    # 2 * 1000.00 + 1 * 550.50 = 2550.50
    assert Decimal(body["total_amount"]) == Decimal("2550.50")
    assert len(body["items"]) == 2
    items_by_pid = {item["product_id"]: item for item in body["items"]}
    assert items_by_pid[prod_a1]["product_name"] == "Silk Stole"
    assert Decimal(items_by_pid[prod_a1]["unit_price"]) == Decimal("1000.00")
    assert Decimal(items_by_pid[prod_a1]["line_total"]) == Decimal("2000.00")
    assert Decimal(items_by_pid[prod_a2]["unit_price"]) == Decimal("550.50")
    assert Decimal(items_by_pid[prod_a2]["line_total"]) == Decimal("550.50")

    # Verify inventory was deducted in PostgreSQL: 20 -> 18, 5 -> 4
    with Session(bind=get_engine()) as db:
        inv1 = db.scalar(select(Inventory).where(Inventory.product_id == test_env["prod_a1"]))
        inv2 = db.scalar(select(Inventory).where(Inventory.product_id == test_env["prod_a2"]))
        assert inv1 is not None and inv1.available_quantity == 18
        assert inv2 is not None and inv2.available_quantity == 4


def test_rollback_when_one_item_fails_insufficient_stock(
    client: TestClient,
    test_env: dict[str, uuid.UUID],
) -> None:
    store_a = str(test_env["store_a"])
    cust_a = str(test_env["cust_a"])
    prod_a1 = str(test_env["prod_a1"])
    prod_a2 = str(test_env["prod_a2"])

    # prod_a1 has 18 in stock, prod_a2 only has 4 -> requesting 10 of prod_a2 must fail & roll back prod_a1
    response = client.post(
        "/api/v1/orders",
        json={
            "store_id": store_a,
            "customer_id": cust_a,
            "order_number": f"FAIL-ROLLBACK-{uuid.uuid4().hex[:6]}",
            "items": [
                {"product_id": prod_a1, "quantity": 3},
                {"product_id": prod_a2, "quantity": 10},
            ],
        },
    )
    assert response.status_code == 400

    # Verify neither inventory item changed and no partial order exists
    with Session(bind=get_engine()) as db:
        inv1 = db.scalar(select(Inventory).where(Inventory.product_id == test_env["prod_a1"]))
        inv2 = db.scalar(select(Inventory).where(Inventory.product_id == test_env["prod_a2"]))
        assert inv1 is not None and inv1.available_quantity == 18
        assert inv2 is not None and inv2.available_quantity == 4


def test_invalid_quantity_customer_inactive_product_and_cross_store_checks(
    client: TestClient,
    test_env: dict[str, uuid.UUID],
) -> None:
    store_a = str(test_env["store_a"])
    store_b = str(test_env["store_b"])
    cust_a = str(test_env["cust_a"])
    cust_b = str(test_env["cust_b"])
    prod_a1 = str(test_env["prod_a1"])
    prod_a_inactive = str(test_env["prod_a_inactive"])
    prod_b1 = str(test_env["prod_b1"])

    # Invalid quantities & empty items
    assert (
        client.post(
            "/api/v1/orders",
            json={
                "store_id": store_a,
                "customer_id": cust_a,
                "items": [{"product_id": prod_a1, "quantity": 0}],
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/orders",
            json={
                "store_id": store_a,
                "customer_id": cust_a,
                "items": [{"product_id": prod_a1, "quantity": -2}],
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/orders",
            json={"store_id": store_a, "customer_id": cust_a, "items": []},
        ).status_code
        == 422
    )

    # Non-existent customer & foreign-store customer
    assert (
        client.post(
            "/api/v1/orders",
            json={
                "store_id": store_a,
                "customer_id": str(uuid.uuid4()),
                "items": [{"product_id": prod_a1, "quantity": 1}],
            },
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/v1/orders",
            json={
                "store_id": store_a,
                "customer_id": cust_b,
                "items": [{"product_id": prod_a1, "quantity": 1}],
            },
        ).status_code
        == 404
    )

    # Non-existent product, foreign-store product, and inactive product
    assert (
        client.post(
            "/api/v1/orders",
            json={
                "store_id": store_a,
                "customer_id": cust_a,
                "items": [{"product_id": str(uuid.uuid4()), "quantity": 1}],
            },
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/v1/orders",
            json={
                "store_id": store_a,
                "customer_id": cust_a,
                "items": [{"product_id": prod_b1, "quantity": 1}],
            },
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/v1/orders",
            json={
                "store_id": store_a,
                "customer_id": cust_a,
                "items": [{"product_id": prod_a_inactive, "quantity": 1}],
            },
        ).status_code
        == 400
    )

    # Mismatched query store_id on POST -> 403
    assert (
        client.post(
            "/api/v1/orders",
            params={"store_id": store_b},
            json={
                "store_id": store_a,
                "customer_id": cust_a,
                "items": [{"product_id": prod_a1, "quantity": 1}],
            },
        ).status_code
        == 403
    )


def test_list_retrieve_items_updates_and_cross_store_isolation(
    client: TestClient,
    test_env: dict[str, uuid.UUID],
) -> None:
    store_a = str(test_env["store_a"])
    store_b = str(test_env["store_b"])
    cust_b = str(test_env["cust_b"])
    prod_b1 = str(test_env["prod_b1"])

    # Create a Store B order as well for cross-store listing isolation
    res_b = client.post(
        "/api/v1/orders",
        json={
            "store_id": store_b,
            "customer_id": cust_b,
            "items": [{"product_id": prod_b1, "quantity": 1}],
        },
    )
    assert res_b.status_code == 201

    # List & paginate Store A orders
    list_a = client.get(
        "/api/v1/orders",
        params={"store_id": store_a, "page": 1, "page_size": 10},
    )
    assert list_a.status_code == 200
    data_a = list_a.json()
    assert data_a["total"] == 1
    assert all(o["store_id"] == store_a for o in data_a["items"])
    order_a_id = data_a["items"][0]["id"]

    # Retrieve single order and order items
    get_a = client.get(f"/api/v1/orders/{order_a_id}", params={"store_id": store_a})
    assert get_a.status_code == 200
    assert get_a.json()["id"] == order_a_id

    items_a = client.get(
        f"/api/v1/orders/{order_a_id}/items",
        params={"store_id": store_a},
    )
    assert items_a.status_code == 200
    assert len(items_a.json()) == 2

    # Supported status transitions: pending -> confirmed -> paid -> fulfilled
    for next_status in ("confirmed", "paid", "fulfilled"):
        patch_res = client.patch(
            f"/api/v1/orders/{order_a_id}",
            params={"store_id": store_a},
            json={"status": next_status},
        )
        assert patch_res.status_code == 200
        assert patch_res.json()["status"] == next_status

    # Cannot cancel an already fulfilled order
    bad_cancel = client.patch(
        f"/api/v1/orders/{order_a_id}",
        params={"store_id": store_a},
        json={"status": "cancelled"},
    )
    assert bad_cancel.status_code == 400

    # Cross-store access to Store A's order using Store B's store_id -> 404
    assert (
        client.get(f"/api/v1/orders/{order_a_id}", params={"store_id": store_b}).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/orders/{order_a_id}/items",
            params={"store_id": store_b},
        ).status_code
        == 404
    )
    assert (
        client.patch(
            f"/api/v1/orders/{order_a_id}",
            params={"store_id": store_b},
            json={"notes": "Hijack"},
        ).status_code
        == 404
    )


def test_cancellation_restores_stock_once_and_duplicate_order_behavior(
    client: TestClient,
    test_env: dict[str, uuid.UUID],
) -> None:
    store_a = str(test_env["store_a"])
    cust_a = str(test_env["cust_a"])
    prod_a1 = str(test_env["prod_a1"])

    custom_order_number = f"ORD-UNIQ-{uuid.uuid4().hex[:6]}"
    created = client.post(
        "/api/v1/orders",
        json={
            "store_id": store_a,
            "customer_id": cust_a,
            "order_number": custom_order_number,
            "items": [{"product_id": prod_a1, "quantity": 3}],
        },
    )
    assert created.status_code == 201
    order_id = created.json()["id"]

    # Explicit duplicate order_number in same store is rejected (409)
    dup_num = client.post(
        "/api/v1/orders",
        json={
            "store_id": store_a,
            "customer_id": cust_a,
            "order_number": custom_order_number,
            "items": [{"product_id": prod_a1, "quantity": 1}],
        },
    )
    assert dup_num.status_code == 409

    # Repeated POST without order_number creates a separate order (no idempotency_key column)
    second_auto = client.post(
        "/api/v1/orders",
        json={
            "store_id": store_a,
            "customer_id": cust_a,
            "items": [{"product_id": prod_a1, "quantity": 1}],
        },
    )
    assert second_auto.status_code == 201
    assert second_auto.json()["id"] != order_id

    # Stock before cancelling `created` (18 - 3 - 1 = 14)
    with Session(bind=get_engine()) as db:
        inv = db.scalar(select(Inventory).where(Inventory.product_id == test_env["prod_a1"]))
        assert inv is not None and inv.available_quantity == 14

    # Cancel `created` -> restores 3 units once (14 -> 17)
    cancelled = client.patch(
        f"/api/v1/orders/{order_id}",
        params={"store_id": store_a},
        json={"status": "cancelled", "notes": "Customer requested cancellation"},
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"

    with Session(bind=get_engine()) as db:
        inv = db.scalar(select(Inventory).where(Inventory.product_id == test_env["prod_a1"]))
        assert inv is not None and inv.available_quantity == 17

    # Repeated cancellation rejected (409) and does NOT double-restore stock
    re_cancel = client.patch(
        f"/api/v1/orders/{order_id}",
        params={"store_id": store_a},
        json={"status": "cancelled"},
    )
    assert re_cancel.status_code == 409

    with Session(bind=get_engine()) as db:
        inv = db.scalar(select(Inventory).where(Inventory.product_id == test_env["prod_a1"]))
        assert inv is not None and inv.available_quantity == 17
