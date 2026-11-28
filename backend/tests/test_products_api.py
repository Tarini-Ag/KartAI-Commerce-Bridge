"""Integration tests for Product Management API against PostgreSQL."""

from __future__ import annotations

import uuid
from collections.abc import Generator
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_engine
from app.main import app
from app.models.product import Product
from app.models.seller import Seller
from app.models.store import Store


@pytest.fixture(scope="module")
def client() -> Generator[TestClient, None, None]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="module")
def test_stores() -> Generator[dict[str, uuid.UUID], None, None]:
    """Create isolated test seller and two stores in PostgreSQL, then clean up."""
    engine = get_engine()
    suffix = uuid.uuid4().hex[:10]

    with Session(bind=engine, expire_on_commit=False) as db:
        seller = Seller(
            name=f"Test Seller {suffix}",
            email=f"test-seller-{suffix}@kartai.local",
            status="active",
        )
        db.add(seller)
        db.flush()

        store_a = Store(
            seller_id=seller.id,
            name=f"Store A {suffix}",
            slug=f"store-a-{suffix}",
            default_currency="INR",
        )
        store_b = Store(
            seller_id=seller.id,
            name=f"Store B {suffix}",
            slug=f"store-b-{suffix}",
            default_currency="USD",
        )
        db.add_all([store_a, store_b])
        db.commit()
        seller_id = seller.id
        store_a_id = store_a.id
        store_b_id = store_b.id

    try:
        yield {"store_a": store_a_id, "store_b": store_b_id}
    finally:
        with Session(bind=engine) as db:
            persisted_seller = db.scalar(select(Seller).where(Seller.id == seller_id))
            if persisted_seller is not None:
                db.delete(persisted_seller)
                db.commit()


def test_create_product(
    client: TestClient,
    test_stores: dict[str, uuid.UUID],
) -> None:
    store_a = str(test_stores["store_a"])
    response = client.post(
        "/api/v1/products",
        json={
            "store_id": store_a,
            "name": "Organic Cotton Kurta",
            "description": "Breathable handloom kurta for summer wear.",
            "sku": "KURTA-001",
            "category": "Apparel",
            "price": "1499.50",
            "currency": "inr",
            "is_active": True,
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["store_id"] == store_a
    assert body["name"] == "Organic Cotton Kurta"
    assert body["sku"] == "KURTA-001"
    assert body["category"] == "Apparel"
    assert Decimal(body["price"]) == Decimal("1499.50")
    assert body["currency"] == "INR"
    assert body["is_active"] is True
    assert "id" in body


def test_duplicate_sku_per_store_and_same_sku_across_stores(
    client: TestClient,
    test_stores: dict[str, uuid.UUID],
) -> None:
    store_a = str(test_stores["store_a"])
    store_b = str(test_stores["store_b"])

    first = client.post(
        "/api/v1/products",
        json={
            "store_id": store_a,
            "name": "Canvas Tote Bag",
            "sku": "BAG-DUP-1",
            "category": "Accessories",
            "price": "599.00",
            "currency": "INR",
        },
    )
    assert first.status_code == 201

    duplicate = client.post(
        "/api/v1/products",
        json={
            "store_id": store_a,
            "name": "Duplicate SKU Tote",
            "sku": "BAG-DUP-1",
            "category": "Accessories",
            "price": "699.00",
            "currency": "INR",
        },
    )
    assert duplicate.status_code == 409

    other_store = client.post(
        "/api/v1/products",
        json={
            "store_id": store_b,
            "name": "Store B Tote Bag",
            "sku": "BAG-DUP-1",
            "category": "Accessories",
            "price": "19.99",
            "currency": "USD",
        },
    )
    assert other_store.status_code == 201
    assert other_store.json()["store_id"] == store_b


def test_invalid_price_and_payload_validation(
    client: TestClient,
    test_stores: dict[str, uuid.UUID],
) -> None:
    store_a = str(test_stores["store_a"])

    neg_price = client.post(
        "/api/v1/products",
        json={
            "store_id": store_a,
            "name": "Invalid Price Item",
            "sku": "NEG-001",
            "price": "-25.00",
            "currency": "INR",
        },
    )
    assert neg_price.status_code == 422

    bad_currency = client.post(
        "/api/v1/products",
        json={
            "store_id": store_a,
            "name": "Invalid Currency Item",
            "sku": "CUR-001",
            "price": "100.00",
            "currency": "IN",
        },
    )
    assert bad_currency.status_code == 422

    blank_name = client.post(
        "/api/v1/products",
        json={
            "store_id": store_a,
            "name": "   ",
            "sku": "BLK-001",
            "price": "100.00",
            "currency": "INR",
        },
    )
    assert blank_name.status_code == 422


def test_list_products_pagination_and_filters(
    client: TestClient,
    test_stores: dict[str, uuid.UUID],
) -> None:
    store_a = str(test_stores["store_a"])
    store_b = str(test_stores["store_b"])

    items_to_create = [
        {
            "store_id": store_a,
            "name": "Ceramic Espresso Cup",
            "sku": "MUG-101",
            "category": "Homeware",
            "price": "450.00",
            "currency": "INR",
            "is_active": True,
        },
        {
            "store_id": store_a,
            "name": "Ceramic Matcha Bowl",
            "sku": "MUG-102",
            "category": "Homeware",
            "price": "850.00",
            "currency": "INR",
            "is_active": False,
        },
    ]
    for item in items_to_create:
        res = client.post("/api/v1/products", json=item)
        assert res.status_code == 201, res.text

    page_res = client.get(
        "/api/v1/products",
        params={"store_id": store_a, "page": 1, "page_size": 2},
    )
    assert page_res.status_code == 200
    page_data = page_res.json()
    assert page_data["page"] == 1
    assert page_data["page_size"] == 2
    assert len(page_data["items"]) == 2
    assert page_data["total"] >= 4
    assert page_data["total_pages"] >= 2
    assert all(p["store_id"] == store_a for p in page_data["items"])

    search_res = client.get(
        "/api/v1/products",
        params={"store_id": store_a, "search": "ceramic", "category": "homeware"},
    )
    assert search_res.status_code == 200
    search_data = search_res.json()
    assert search_data["total"] == 2

    active_only = client.get(
        "/api/v1/products",
        params={
            "store_id": store_a,
            "search": "ceramic",
            "is_active": "true",
        },
    )
    assert active_only.status_code == 200
    assert active_only.json()["total"] == 1
    assert active_only.json()["items"][0]["sku"] == "MUG-101"

    inactive_only = client.get(
        "/api/v1/products",
        params={
            "store_id": store_a,
            "search": "ceramic",
            "is_active": "false",
        },
    )
    assert inactive_only.status_code == 200
    assert inactive_only.json()["total"] == 1
    assert inactive_only.json()["items"][0]["sku"] == "MUG-102"

    store_b_list = client.get("/api/v1/products", params={"store_id": store_b})
    assert store_b_list.status_code == 200
    assert all(p["store_id"] == store_b for p in store_b_list.json()["items"])
    assert not any(p["sku"] == "MUG-101" for p in store_b_list.json()["items"])


def test_get_and_update_product(
    client: TestClient,
    test_stores: dict[str, uuid.UUID],
) -> None:
    store_a = str(test_stores["store_a"])
    created = client.post(
        "/api/v1/products",
        json={
            "store_id": store_a,
            "name": "Brass Desk Lamp",
            "description": "Warm ambient lighting",
            "sku": "LAMP-001",
            "category": "Lighting",
            "price": "2200.00",
            "currency": "INR",
        },
    )
    assert created.status_code == 201
    product_id = created.json()["id"]

    fetched = client.get(f"/api/v1/products/{product_id}", params={"store_id": store_a})
    assert fetched.status_code == 200
    assert fetched.json()["sku"] == "LAMP-001"

    updated = client.patch(
        f"/api/v1/products/{product_id}",
        params={"store_id": store_a},
        json={
            "name": "Brushed Brass Desk Lamp",
            "price": "2499.00",
            "category": "Home Lighting",
        },
    )
    assert updated.status_code == 200
    updated_data = updated.json()
    assert updated_data["name"] == "Brushed Brass Desk Lamp"
    assert Decimal(updated_data["price"]) == Decimal("2499.00")
    assert updated_data["category"] == "Home Lighting"
    assert updated_data["sku"] == "LAMP-001"

    invalid_patch = client.patch(
        f"/api/v1/products/{product_id}",
        params={"store_id": store_a},
        json={"price": "-5.00"},
    )
    assert invalid_patch.status_code == 422

    refetched = client.get(f"/api/v1/products/{product_id}", params={"store_id": store_a})
    assert refetched.status_code == 200
    assert refetched.json()["name"] == "Brushed Brass Desk Lamp"


def test_deactivate_product_soft_delete_preserves_record(
    client: TestClient,
    test_stores: dict[str, uuid.UUID],
) -> None:
    store_a = str(test_stores["store_a"])
    created = client.post(
        "/api/v1/products",
        json={
            "store_id": store_a,
            "name": "Linen Throw Pillow",
            "sku": "PILLOW-001",
            "category": "Decor",
            "price": "799.00",
            "currency": "INR",
        },
    )
    assert created.status_code == 201
    product_id = created.json()["id"]

    deleted = client.delete(
        f"/api/v1/products/{product_id}",
        params={"store_id": store_a},
    )
    assert deleted.status_code == 200
    assert deleted.json()["is_active"] is False

    # Verify record still exists in PostgreSQL with is_active=False
    with Session(bind=get_engine()) as db:
        row = db.scalar(select(Product).where(Product.id == uuid.UUID(product_id)))
        assert row is not None
        assert row.is_active is False


def test_cross_store_access_prevention(
    client: TestClient,
    test_stores: dict[str, uuid.UUID],
) -> None:
    store_a = str(test_stores["store_a"])
    store_b = str(test_stores["store_b"])

    created = client.post(
        "/api/v1/products",
        json={
            "store_id": store_a,
            "name": "Store A Private Item",
            "sku": "PRIV-A-1",
            "price": "999.00",
            "currency": "INR",
        },
    )
    assert created.status_code == 201
    product_id = created.json()["id"]

    # Store B cannot read, update, or deactivate Store A's product
    assert (
        client.get(f"/api/v1/products/{product_id}", params={"store_id": store_b}).status_code
        == 404
    )
    assert (
        client.patch(
            f"/api/v1/products/{product_id}",
            params={"store_id": store_b},
            json={"name": "Hijacked Name"},
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/api/v1/products/{product_id}",
            params={"store_id": store_b},
        ).status_code
        == 404
    )

    # Mismatched query store_id on creation is rejected with 403
    mismatch = client.post(
        "/api/v1/products",
        params={"store_id": store_b},
        json={
            "store_id": store_a,
            "name": "Mismatched Store Item",
            "sku": "MISMATCH-1",
            "price": "100.00",
            "currency": "INR",
        },
    )
    assert mismatch.status_code == 403

    # Confirm Store A product remained untouched and active
    verify_a = client.get(f"/api/v1/products/{product_id}", params={"store_id": store_a})
    assert verify_a.status_code == 200
    assert verify_a.json()["name"] == "Store A Private Item"
    assert verify_a.json()["is_active"] is True
