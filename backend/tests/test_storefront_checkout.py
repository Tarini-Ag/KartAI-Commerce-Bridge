"""Integration tests for POST /api/v1/storefront/checkout."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import delete, func, select

from app.db import SessionLocal
from app.main import app
from app.models.customer import Customer
from app.models.inventory import Inventory
from app.models.order import Order
from app.models.order_item import OrderItem
from app.models.product import Product
from app.models.seller import Seller
from app.models.store import Store


@pytest.fixture()
def storefront_env(monkeypatch: pytest.MonkeyPatch):
    """Create isolated demo store, cross-store, products, inventory, and existing customer."""
    suffix = uuid.uuid4().hex[:8]
    with SessionLocal() as db:
        seller = Seller(
            name=f"Storefront Seller {suffix}",
            email=f"storefront-seller-{suffix}@example.com",
            phone="+919800000101",
            status="active",
        )
        db.add(seller)
        db.flush()

        demo_store = Store(
            seller_id=seller.id,
            name=f"Storefront Demo {suffix}",
            slug=f"storefront-demo-{suffix}",
            default_currency="INR",
            timezone="Asia/Kolkata",
            is_active=True,
        )
        other_store = Store(
            seller_id=seller.id,
            name=f"Storefront Other {suffix}",
            slug=f"storefront-other-{suffix}",
            default_currency="INR",
            timezone="Asia/Kolkata",
            is_active=True,
        )
        db.add_all([demo_store, other_store])
        db.flush()

        kurta = Product(
            store_id=demo_store.id,
            name="Test Indigo Kurta",
            sku=f"SF-KURTA-{suffix}",
            price=Decimal("1250.00"),
            currency="INR",
            is_active=True,
        )
        dupatta = Product(
            store_id=demo_store.id,
            name="Test Cotton Dupatta",
            sku=f"SF-DUP-{suffix}",
            price=Decimal("450.50"),
            currency="INR",
            is_active=True,
        )
        inactive_product = Product(
            store_id=demo_store.id,
            name="Archived Shawl",
            sku=f"SF-INACT-{suffix}",
            price=Decimal("900.00"),
            currency="INR",
            is_active=False,
        )
        untracked_product = Product(
            store_id=demo_store.id,
            name="Untracked Tote",
            sku=f"SF-UNTRK-{suffix}",
            price=Decimal("350.00"),
            currency="INR",
            is_active=True,
        )
        other_store_product = Product(
            store_id=other_store.id,
            name="Other Store Saree",
            sku=f"SF-OTHER-{suffix}",
            price=Decimal("2100.00"),
            currency="INR",
            is_active=True,
        )
        db.add_all(
            [
                kurta,
                dupatta,
                inactive_product,
                untracked_product,
                other_store_product,
            ]
        )
        db.flush()

        kurta_inv = Inventory(
            store_id=demo_store.id,
            product_id=kurta.id,
            available_quantity=10,
            low_stock_threshold=2,
        )
        dupatta_inv = Inventory(
            store_id=demo_store.id,
            product_id=dupatta.id,
            available_quantity=2,
            low_stock_threshold=1,
        )
        inactive_inv = Inventory(
            store_id=demo_store.id,
            product_id=inactive_product.id,
            available_quantity=5,
            low_stock_threshold=1,
        )
        other_inv = Inventory(
            store_id=other_store.id,
            product_id=other_store_product.id,
            available_quantity=5,
            low_stock_threshold=1,
        )
        existing_customer = Customer(
            store_id=demo_store.id,
            name="Returning Buyer",
            phone="+919988776655",
            email="returning@example.com",
            metadata_json={"vip": True, "source": "whatsapp"},
        )
        db.add_all([kurta_inv, dupatta_inv, inactive_inv, other_inv, existing_customer])
        db.commit()

        fixture_data = {
            "seller_id": seller.id,
            "demo_store_id": demo_store.id,
            "other_store_id": other_store.id,
            "kurta_id": kurta.id,
            "kurta_sku": kurta.sku,
            "dupatta_id": dupatta.id,
            "dupatta_sku": dupatta.sku,
            "inactive_product_id": inactive_product.id,
            "untracked_product_id": untracked_product.id,
            "other_store_product_id": other_store_product.id,
            "existing_customer_id": existing_customer.id,
        }

    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("ENABLE_DEMO_STORE", "true")
    monkeypatch.setenv("DEMO_STORE_ID", str(fixture_data["demo_store_id"]))

    try:
        with TestClient(app) as client:
            yield client, fixture_data
    finally:
        with SessionLocal() as cleanup_db:
            store_ids = [fixture_data["demo_store_id"], fixture_data["other_store_id"]]
            order_ids = list(
                cleanup_db.scalars(select(Order.id).where(Order.store_id.in_(store_ids)))
            )
            if order_ids:
                cleanup_db.execute(
                    delete(OrderItem).where(OrderItem.order_id.in_(order_ids))
                )
            cleanup_db.execute(delete(Order).where(Order.store_id.in_(store_ids)))
            cleanup_db.execute(
                delete(Inventory).where(Inventory.store_id.in_(store_ids))
            )
            cleanup_db.execute(delete(Product).where(Product.store_id.in_(store_ids)))
            cleanup_db.execute(delete(Customer).where(Customer.store_id.in_(store_ids)))
            cleanup_db.execute(delete(Store).where(Store.id.in_(store_ids)))
            cleanup_db.execute(
                delete(Seller).where(Seller.id == fixture_data["seller_id"])
            )
            cleanup_db.commit()


def test_storefront_checkout_success_and_pii_free_response(storefront_env):
    client, ids = storefront_env
    token = uuid.uuid4()

    response = client.post(
        "/api/v1/storefront/checkout",
        json={
            "checkout_token": str(token),
            "name": "Aarav Sharma",
            "phone": "+919876543210",
            "email": "Aarav@Example.com",
            "delivery_address": "42 MG Road, Bengaluru 560001",
            "items": [
                {"product_id": str(ids["kurta_id"]), "quantity": 2},
                {"product_id": str(ids["dupatta_id"]), "quantity": 1},
            ],
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["order_number"] == f"CHK-{token.hex.upper()}"
    assert body["status"] == "pending"
    assert Decimal(body["total_amount"]) == Decimal("2950.50")
    assert body["currency"] == "INR"
    assert "placed_at" in body
    assert len(body["items"]) == 2
    assert {
        "order_id",
        "order_number",
        "status",
        "total_amount",
        "currency",
        "placed_at",
        "items",
    } == set(body.keys())

    # Confirm no customer PII or internal customer_id leaks in the response
    for forbidden in ("phone", "email", "delivery_address", "address", "metadata_json", "notes", "customer_id"):
        assert forbidden not in body


def test_storefront_checkout_creates_new_customer_and_normalizes_phone(storefront_env):
    client, ids = storefront_env
    token = uuid.uuid4()

    response = client.post(
        "/api/v1/storefront/checkout",
        json={
            "checkout_token": str(token),
            "name": "  Meera Nair  ",
            "phone": "+91 98765-43211",
            "email": "  MEERA@Example.COM ",
            "delivery_address": "  12 Park Street, Kolkata  ",
            "items": [{"product_id": str(ids["kurta_id"]), "quantity": 1}],
        },
    )

    assert response.status_code == 201
    order_id = uuid.UUID(response.json()["order_id"])

    with SessionLocal() as db:
        order = db.get(Order, order_id)
        assert order is not None
        assert order.store_id == ids["demo_store_id"]
        assert order.notes == "Delivery Address: 12 Park Street, Kolkata"

        customer = db.get(Customer, order.customer_id)
        assert customer is not None
        assert customer.store_id == ids["demo_store_id"]
        assert customer.name == "Meera Nair"
        assert customer.phone == "+919876543211"
        assert customer.email == "meera@example.com"
        assert customer.metadata_json == {
            "delivery_address": "12 Park Street, Kolkata"
        }


def test_storefront_checkout_reuses_existing_customer_and_preserves_metadata(storefront_env):
    client, ids = storefront_env
    token = uuid.uuid4()

    response = client.post(
        "/api/v1/storefront/checkout",
        json={
            "checkout_token": str(token),
            "name": "Returning Buyer Updated",
            "phone": "+91 (9988) 776-655",
            "email": "returning@example.com",
            "delivery_address": "88 Residency Road, Bengaluru",
            "items": [{"product_id": str(ids["kurta_id"]), "quantity": 1}],
        },
    )

    assert response.status_code == 201
    order_id = uuid.UUID(response.json()["order_id"])

    with SessionLocal() as db:
        order = db.get(Order, order_id)
        assert order is not None
        assert order.customer_id == ids["existing_customer_id"]
        assert order.notes == "Delivery Address: 88 Residency Road, Bengaluru"

        customer = db.get(Customer, ids["existing_customer_id"])
        assert customer is not None
        assert customer.name == "Returning Buyer Updated"
        assert customer.metadata_json == {
            "vip": True,
            "source": "whatsapp",
            "delivery_address": "88 Residency Road, Bengaluru",
        }


def test_storefront_checkout_ignores_spoofed_pricing_store_and_status(storefront_env):
    client, ids = storefront_env
    token = uuid.uuid4()

    response = client.post(
        "/api/v1/storefront/checkout",
        json={
            "checkout_token": str(token),
            "store_id": str(ids["other_store_id"]),
            "seller_id": str(ids["seller_id"]),
            "status": "delivered",
            "total_amount": "1.00",
            "name": "Priya Patel",
            "phone": "+919111122222",
            "delivery_address": "701 CG Road, Ahmedabad",
            "items": [
                {
                    "product_id": str(ids["kurta_id"]),
                    "quantity": 3,
                    "unit_price": "0.01",
                    "line_total": "0.03",
                }
            ],
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "pending"
    assert Decimal(body["total_amount"]) == Decimal("3750.00")
    assert Decimal(body["items"][0]["unit_price"]) == Decimal("1250.00")
    assert Decimal(body["items"][0]["line_total"]) == Decimal("3750.00")

    with SessionLocal() as db:
        order = db.get(Order, uuid.UUID(body["order_id"]))
        assert order is not None
        assert order.store_id == ids["demo_store_id"]


def test_storefront_checkout_deducts_inventory_in_postgres(storefront_env):
    client, ids = storefront_env

    response = client.post(
        "/api/v1/storefront/checkout",
        json={
            "checkout_token": str(uuid.uuid4()),
            "name": "Kabir Verma",
            "phone": "+919222233333",
            "delivery_address": "15 Connaught Place, New Delhi",
            "items": [
                {"product_id": str(ids["kurta_id"]), "quantity": 4},
                {"product_id": str(ids["dupatta_id"]), "quantity": 2},
            ],
        },
    )

    assert response.status_code == 201

    with SessionLocal() as db:
        kurta_inv = db.scalar(
            select(Inventory).where(
                Inventory.store_id == ids["demo_store_id"],
                Inventory.product_id == ids["kurta_id"],
            )
        )
        dupatta_inv = db.scalar(
            select(Inventory).where(
                Inventory.store_id == ids["demo_store_id"],
                Inventory.product_id == ids["dupatta_id"],
            )
        )
        assert kurta_inv is not None and kurta_inv.available_quantity == 6
        assert dupatta_inv is not None and dupatta_inv.available_quantity == 0


def test_storefront_checkout_rolls_back_inventory_and_new_customer_on_insufficient_stock(
    storefront_env,
):
    client, ids = storefront_env
    phone = "+919333344444"

    response = client.post(
        "/api/v1/storefront/checkout",
        json={
            "checkout_token": str(uuid.uuid4()),
            "name": "Rollback Buyer",
            "phone": phone,
            "delivery_address": "99 Baner Road, Pune",
            "items": [
                {"product_id": str(ids["kurta_id"]), "quantity": 3},
                {"product_id": str(ids["dupatta_id"]), "quantity": 99},
            ],
        },
    )

    assert response.status_code == 400
    assert "Insufficient stock" in response.json()["detail"]

    with SessionLocal() as db:
        kurta_inv = db.scalar(
            select(Inventory).where(Inventory.product_id == ids["kurta_id"])
        )
        dupatta_inv = db.scalar(
            select(Inventory).where(Inventory.product_id == ids["dupatta_id"])
        )
        customer = db.scalar(
            select(Customer).where(
                Customer.store_id == ids["demo_store_id"],
                Customer.phone == phone,
            )
        )
        assert kurta_inv is not None and kurta_inv.available_quantity == 10
        assert dupatta_inv is not None and dupatta_inv.available_quantity == 2
        assert customer is None


def test_storefront_checkout_rejects_inactive_and_cross_store_products(storefront_env):
    client, ids = storefront_env

    inactive_resp = client.post(
        "/api/v1/storefront/checkout",
        json={
            "checkout_token": str(uuid.uuid4()),
            "name": "Buyer One",
            "phone": "+919444455555",
            "delivery_address": "10 Anna Salai, Chennai",
            "items": [{"product_id": str(ids["inactive_product_id"]), "quantity": 1}],
        },
    )
    assert inactive_resp.status_code == 400
    assert "is inactive" in inactive_resp.json()["detail"]

    cross_store_resp = client.post(
        "/api/v1/storefront/checkout",
        json={
            "checkout_token": str(uuid.uuid4()),
            "name": "Buyer Two",
            "phone": "+919444455556",
            "delivery_address": "11 Anna Salai, Chennai",
            "items": [{"product_id": str(ids["other_store_product_id"]), "quantity": 1}],
        },
    )
    assert cross_store_resp.status_code == 404


def test_storefront_checkout_rejects_untracked_inventory(storefront_env):
    client, ids = storefront_env

    response = client.post(
        "/api/v1/storefront/checkout",
        json={
            "checkout_token": str(uuid.uuid4()),
            "name": "Untracked Buyer",
            "phone": "+919555566666",
            "delivery_address": "5 Linking Road, Mumbai",
            "items": [{"product_id": str(ids["untracked_product_id"]), "quantity": 1}],
        },
    )

    assert response.status_code == 400
    assert "Inventory record not found" in response.json()["detail"]


@pytest.mark.parametrize(
    "bad_override",
    [
        {"items": []},
        {"items": [{"product_id": "KURTA", "quantity": 0}]},
        {"items": [{"product_id": "KURTA", "quantity": -2}]},
        {"items": [{"product_id": "KURTA", "quantity": 1}, {"product_id": "KURTA", "quantity": 2}]},
        {"phone": "not-a-phone"},
        {"delivery_address": "   "},
        {"name": "   "},
    ],
)
def test_storefront_checkout_validation_errors(storefront_env, bad_override):
    client, ids = storefront_env
    payload = {
        "checkout_token": str(uuid.uuid4()),
        "name": "Valid Buyer",
        "phone": "+919666677777",
        "delivery_address": "21 Jubilee Hills, Hyderabad",
        "items": [{"product_id": str(ids["kurta_id"]), "quantity": 1}],
    }
    if "items" in bad_override:
        items = []
        for item in bad_override["items"]:
            items.append(
                {
                    "product_id": str(ids["kurta_id"]) if item["product_id"] == "KURTA" else item["product_id"],
                    "quantity": item["quantity"],
                }
            )
        payload["items"] = items
    else:
        payload.update(bad_override)

    response = client.post("/api/v1/storefront/checkout", json=payload)
    assert response.status_code == 422


def test_storefront_checkout_duplicate_token_is_idempotent(storefront_env):
    client, ids = storefront_env
    token = uuid.uuid4()
    payload = {
        "checkout_token": str(token),
        "name": "Retry Buyer",
        "phone": "+91 97777-88888",
        "email": "retry@example.com",
        "delivery_address": "50 FC Road, Pune",
        "items": [{"product_id": str(ids["kurta_id"]), "quantity": 2}],
    }

    first = client.post("/api/v1/storefront/checkout", json=payload)
    second = client.post("/api/v1/storefront/checkout", json=payload)

    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["order_id"] == first.json()["order_id"]
    assert second.json()["order_number"] == first.json()["order_number"]

    with SessionLocal() as db:
        kurta_inv = db.scalar(
            select(Inventory).where(Inventory.product_id == ids["kurta_id"])
        )
        order_count = db.scalar(
            select(func.count(Order.id)).where(
                Order.store_id == ids["demo_store_id"],
                Order.order_number == first.json()["order_number"],
            )
        )
        assert kurta_inv is not None and kurta_inv.available_quantity == 8
        assert order_count == 1


def test_storefront_checkout_rejects_token_reuse_with_different_payload(storefront_env):
    client, ids = storefront_env
    token = uuid.uuid4()
    base_payload = {
        "checkout_token": str(token),
        "name": "Conflict Buyer",
        "phone": "+919888899999",
        "email": "conflict@example.com",
        "delivery_address": "101 Koramangala, Bengaluru",
        "items": [{"product_id": str(ids["kurta_id"]), "quantity": 1}],
    }

    first = client.post("/api/v1/storefront/checkout", json=base_payload)
    assert first.status_code == 201

    diff_cart = dict(base_payload)
    diff_cart["items"] = [{"product_id": str(ids["kurta_id"]), "quantity": 2}]
    assert client.post("/api/v1/storefront/checkout", json=diff_cart).status_code == 409

    diff_address = dict(base_payload)
    diff_address["delivery_address"] = "Different Street, Bengaluru"
    assert client.post("/api/v1/storefront/checkout", json=diff_address).status_code == 409

    diff_phone = dict(base_payload)
    diff_phone["phone"] = "+919000011111"
    assert client.post("/api/v1/storefront/checkout", json=diff_phone).status_code == 409

    with SessionLocal() as db:
        kurta_inv = db.scalar(
            select(Inventory).where(Inventory.product_id == ids["kurta_id"])
        )
        order_count = db.scalar(
            select(func.count(Order.id)).where(Order.store_id == ids["demo_store_id"])
        )
        assert kurta_inv is not None and kurta_inv.available_quantity == 9
        assert order_count == 1


def test_storefront_checkout_concurrent_duplicate_requests_are_safe(storefront_env):
    _, ids = storefront_env
    token = uuid.uuid4()
    payload = {
        "checkout_token": str(token),
        "name": "Concurrent Buyer",
        "phone": "+919123456780",
        "email": "concurrent@example.com",
        "delivery_address": "12 Indiranagar, Bengaluru",
        "items": [{"product_id": str(ids["kurta_id"]), "quantity": 2}],
    }

    def submit_once():
        with TestClient(app) as local_client:
            resp = local_client.post("/api/v1/storefront/checkout", json=payload)
            return resp.status_code, resp.json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: submit_once(), range(2)))

    statuses = [status_code for status_code, _ in results]
    bodies = [body for _, body in results]

    assert all(code in (200, 201) for code in statuses)
    assert bodies[0]["order_id"] == bodies[1]["order_id"]
    assert bodies[0]["order_number"] == f"CHK-{token.hex.upper()}"

    with SessionLocal() as db:
        kurta_inv = db.scalar(
            select(Inventory).where(Inventory.product_id == ids["kurta_id"])
        )
        order_count = db.scalar(
            select(func.count(Order.id)).where(
                Order.store_id == ids["demo_store_id"],
                Order.order_number == bodies[0]["order_number"],
            )
        )
        assert kurta_inv is not None and kurta_inv.available_quantity == 8
        assert order_count == 1


def test_storefront_checkout_returns_404_when_demo_store_disabled_or_missing(
    storefront_env,
    monkeypatch: pytest.MonkeyPatch,
):
    client, ids = storefront_env
    payload = {
        "checkout_token": str(uuid.uuid4()),
        "name": "Disabled Store Buyer",
        "phone": "+919112233445",
        "delivery_address": "1 MG Road, Bengaluru",
        "items": [{"product_id": str(ids["kurta_id"]), "quantity": 1}],
    }

    monkeypatch.setenv("ENABLE_DEMO_STORE", "false")
    assert client.post("/api/v1/storefront/checkout", json=payload).status_code == 404

    monkeypatch.setenv("ENABLE_DEMO_STORE", "true")
    monkeypatch.setenv("APP_ENV", "production")
    assert client.post("/api/v1/storefront/checkout", json=payload).status_code == 404

    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.delenv("DEMO_STORE_ID", raising=False)
    assert client.post("/api/v1/storefront/checkout", json=payload).status_code == 404


def test_storefront_checkout_concurrent_distinct_buyers_race_for_final_stock(
    storefront_env,
):
    _, ids = storefront_env

    buyer_one = {
        "checkout_token": str(uuid.uuid4()),
        "name": "Race Buyer One",
        "phone": "+919911100001",
        "delivery_address": "11 Race Course Rd, Bengaluru",
        "items": [{"product_id": str(ids["dupatta_id"]), "quantity": 2}],
    }
    buyer_two = {
        "checkout_token": str(uuid.uuid4()),
        "name": "Race Buyer Two",
        "phone": "+919911100002",
        "delivery_address": "22 Race Course Rd, Bengaluru",
        "items": [{"product_id": str(ids["dupatta_id"]), "quantity": 2}],
    }

    def submit_payload(payload: dict):
        with TestClient(app) as local_client:
            resp = local_client.post("/api/v1/storefront/checkout", json=payload)
            return resp.status_code, resp.json(), payload["phone"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit_payload, [buyer_one, buyer_two]))

    statuses = sorted(code for code, _, _ in results)
    assert statuses == [201, 400]

    winners = [item for item in results if item[0] == 201]
    losers = [item for item in results if item[0] == 400]
    assert len(winners) == 1 and len(losers) == 1
    assert "Insufficient stock" in losers[0][1]["detail"]

    winner_phone = winners[0][2]
    loser_phone = losers[0][2]

    with SessionLocal() as db:
        dupatta_inv = db.scalar(
            select(Inventory).where(Inventory.product_id == ids["dupatta_id"])
        )
        order_count = db.scalar(
            select(func.count(Order.id)).where(Order.store_id == ids["demo_store_id"])
        )
        winner_customer = db.scalar(
            select(Customer).where(
                Customer.store_id == ids["demo_store_id"],
                Customer.phone == winner_phone,
            )
        )
        loser_customer = db.scalar(
            select(Customer).where(
                Customer.store_id == ids["demo_store_id"],
                Customer.phone == loser_phone,
            )
        )
        assert dupatta_inv is not None and dupatta_inv.available_quantity == 0
        assert order_count == 1
        assert winner_customer is not None
        assert loser_customer is None


def test_storefront_checkout_failures_leave_no_partial_orders_or_customers(
    storefront_env,
):
    client, ids = storefront_env

    inactive_resp = client.post(
        "/api/v1/storefront/checkout",
        json={
            "checkout_token": str(uuid.uuid4()),
            "name": "Failed Inactive Buyer",
            "phone": "+919922200001",
            "delivery_address": "1 Fail Street, Mumbai",
            "items": [{"product_id": str(ids["inactive_product_id"]), "quantity": 1}],
        },
    )
    assert inactive_resp.status_code == 400

    untracked_resp = client.post(
        "/api/v1/storefront/checkout",
        json={
            "checkout_token": str(uuid.uuid4()),
            "name": "Failed Untracked Buyer",
            "phone": "+919922200002",
            "delivery_address": "2 Fail Street, Mumbai",
            "items": [{"product_id": str(ids["untracked_product_id"]), "quantity": 1}],
        },
    )
    assert untracked_resp.status_code == 400

    with SessionLocal() as db:
        order_count = db.scalar(
            select(func.count(Order.id)).where(Order.store_id == ids["demo_store_id"])
        )
        order_item_count = db.scalar(
            select(func.count(OrderItem.id)).where(
                OrderItem.store_id == ids["demo_store_id"]
            )
        )
        failed_customers = db.scalar(
            select(func.count(Customer.id)).where(
                Customer.store_id == ids["demo_store_id"],
                Customer.phone.in_(["+919922200001", "+919922200002"]),
            )
        )
        inactive_inv = db.scalar(
            select(Inventory).where(Inventory.product_id == ids["inactive_product_id"])
        )
        assert order_count == 0
        assert order_item_count == 0
        assert failed_customers == 0
        assert inactive_inv is not None and inactive_inv.available_quantity == 5


def test_storefront_checkout_end_to_end_seller_consistency_and_cancellation(
    storefront_env,
):
    client, ids = storefront_env
    store_id = str(ids["demo_store_id"])
    token = uuid.uuid4()

    checkout_resp = client.post(
        "/api/v1/storefront/checkout",
        json={
            "checkout_token": str(token),
            "name": "E2E Buyer",
            "phone": "+91 98111-22334",
            "email": "e2e.buyer@example.com",
            "delivery_address": "42 Residency Road, Bengaluru",
            "items": [
                {"product_id": str(ids["kurta_id"]), "quantity": 2},
                {"product_id": str(ids["dupatta_id"]), "quantity": 1},
            ],
        },
    )
    assert checkout_resp.status_code == 201
    placed = checkout_resp.json()
    order_id = placed["order_id"]
    order_number = placed["order_number"]

    # Seller Orders list shows the buyer-created order
    orders_list_resp = client.get(
        f"/api/v1/orders?store_id={store_id}&search={order_number}"
    )
    assert orders_list_resp.status_code == 200
    orders_list = orders_list_resp.json()
    assert orders_list["total"] == 1
    assert orders_list["items"][0]["id"] == order_id
    assert Decimal(orders_list["items"][0]["total_amount"]) == Decimal("2950.50")

    # Seller Order detail + Customer record reflect full details & delivery address
    order_detail_resp = client.get(f"/api/v1/orders/{order_id}?store_id={store_id}")
    assert order_detail_resp.status_code == 200
    order_detail = order_detail_resp.json()
    assert order_detail["notes"] == "Delivery Address: 42 Residency Road, Bengaluru"
    assert len(order_detail["items"]) == 2

    customer_id = order_detail["customer_id"]
    customer_resp = client.get(f"/api/v1/customers/{customer_id}?store_id={store_id}")
    assert customer_resp.status_code == 200
    customer_data = customer_resp.json()
    assert customer_data["name"] == "E2E Buyer"
    assert customer_data["phone"] == "+919811122334"
    assert customer_data["email"] == "e2e.buyer@example.com"
    assert (
        customer_data["metadata_json"]["delivery_address"]
        == "42 Residency Road, Bengaluru"
    )

    # Seller Inventory reflects deducted quantities
    inv_resp = client.get(f"/api/v1/inventory?store_id={store_id}&page_size=20")
    assert inv_resp.status_code == 200
    qty_by_product = {
        item["product_id"]: item["available_quantity"]
        for item in inv_resp.json()["items"]
    }
    assert qty_by_product[str(ids["kurta_id"])] == 8
    assert qty_by_product[str(ids["dupatta_id"])] == 1

    # Seller cancels order -> stock restores once
    cancel_resp = client.patch(
        f"/api/v1/orders/{order_id}?store_id={store_id}",
        json={"status": "cancelled"},
    )
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["status"] == "cancelled"

    inv_after_cancel = client.get(
        f"/api/v1/inventory?store_id={store_id}&page_size=20"
    ).json()["items"]
    qty_after_cancel = {
        item["product_id"]: item["available_quantity"] for item in inv_after_cancel
    }
    assert qty_after_cancel[str(ids["kurta_id"])] == 10
    assert qty_after_cancel[str(ids["dupatta_id"])] == 2

    # Repeated cancellation is rejected without double-restoring stock
    second_cancel = client.patch(
        f"/api/v1/orders/{order_id}?store_id={store_id}",
        json={"status": "cancelled"},
    )
    assert second_cancel.status_code == 409

    inv_after_second = client.get(
        f"/api/v1/inventory?store_id={store_id}&page_size=20"
    ).json()["items"]
    qty_after_second = {
        item["product_id"]: item["available_quantity"] for item in inv_after_second
    }
    assert qty_after_second[str(ids["kurta_id"])] == 10
    assert qty_after_second[str(ids["dupatta_id"])] == 2
