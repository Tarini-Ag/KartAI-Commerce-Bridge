"""Integration tests for Inventory Management API against PostgreSQL."""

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
from app.models.inventory import Inventory
from app.models.product import Product
from app.models.seller import Seller
from app.models.store import Store


@pytest.fixture(scope="module")
def client() -> Generator[TestClient, None, None]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="module")
def test_catalog() -> Generator[dict[str, uuid.UUID], None, None]:
    """Create isolated test seller, stores, and products in PostgreSQL, then clean up."""
    engine = get_engine()
    suffix = uuid.uuid4().hex[:10]

    with Session(bind=engine, expire_on_commit=False) as db:
        seller = Seller(
            name=f"Inv Seller {suffix}",
            email=f"inv-seller-{suffix}@kartai.local",
            status="active",
        )
        db.add(seller)
        db.flush()

        store_a = Store(
            seller_id=seller.id,
            name=f"Inv Store A {suffix}",
            slug=f"inv-store-a-{suffix}",
            default_currency="INR",
        )
        store_b = Store(
            seller_id=seller.id,
            name=f"Inv Store B {suffix}",
            slug=f"inv-store-b-{suffix}",
            default_currency="INR",
        )
        db.add_all([store_a, store_b])
        db.flush()

        prod_a1 = Product(
            store_id=store_a.id,
            name="Store A Jacket",
            sku=f"INV-A1-{suffix}",
            category="Apparel",
            price=Decimal("2499.00"),
            currency="INR",
        )
        prod_a2 = Product(
            store_id=store_a.id,
            name="Store A Scarf",
            sku=f"INV-A2-{suffix}",
            category="Accessories",
            price=Decimal("599.00"),
            currency="INR",
        )
        prod_a3 = Product(
            store_id=store_a.id,
            name="Store A Cap",
            sku=f"INV-A3-{suffix}",
            category="Accessories",
            price=Decimal("399.00"),
            currency="INR",
        )
        prod_b1 = Product(
            store_id=store_b.id,
            name="Store B Mug",
            sku=f"INV-B1-{suffix}",
            category="Homeware",
            price=Decimal("499.00"),
            currency="INR",
        )
        db.add_all([prod_a1, prod_a2, prod_a3, prod_b1])
        db.commit()

        data = {
            "seller_id": seller.id,
            "store_a": store_a.id,
            "store_b": store_b.id,
            "prod_a1": prod_a1.id,
            "prod_a2": prod_a2.id,
            "prod_a3": prod_a3.id,
            "prod_b1": prod_b1.id,
        }

    try:
        yield data
    finally:
        with Session(bind=engine) as db:
            persisted_seller = db.scalar(
                select(Seller).where(Seller.id == data["seller_id"])
            )
            if persisted_seller is not None:
                db.delete(persisted_seller)
                db.commit()


def test_create_inventory(
    client: TestClient,
    test_catalog: dict[str, uuid.UUID],
) -> None:
    store_a = str(test_catalog["store_a"])
    prod_a1 = str(test_catalog["prod_a1"])

    response = client.post(
        "/api/v1/inventory",
        json={
            "store_id": store_a,
            "product_id": prod_a1,
            "available_quantity": 25,
            "low_stock_threshold": 5,
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["store_id"] == store_a
    assert body["product_id"] == prod_a1
    assert body["available_quantity"] == 25
    assert body["low_stock_threshold"] == 5
    assert body["is_low_stock"] is False
    assert body["stock_status"] == "in_stock"


def test_duplicate_inventory_prevention(
    client: TestClient,
    test_catalog: dict[str, uuid.UUID],
) -> None:
    store_a = str(test_catalog["store_a"])
    prod_a1 = str(test_catalog["prod_a1"])

    duplicate = client.post(
        "/api/v1/inventory",
        json={
            "store_id": store_a,
            "product_id": prod_a1,
            "available_quantity": 10,
            "low_stock_threshold": 2,
        },
    )
    assert duplicate.status_code == 409


def test_product_store_ownership_and_negative_quantity_validation(
    client: TestClient,
    test_catalog: dict[str, uuid.UUID],
) -> None:
    store_a = str(test_catalog["store_a"])
    store_b = str(test_catalog["store_b"])
    prod_b1 = str(test_catalog["prod_b1"])
    prod_a2 = str(test_catalog["prod_a2"])

    # Cannot create inventory in Store A for a product owned by Store B
    wrong_owner = client.post(
        "/api/v1/inventory",
        json={
            "store_id": store_a,
            "product_id": prod_b1,
            "available_quantity": 10,
        },
    )
    assert wrong_owner.status_code == 404

    # Non-existent product rejected
    missing_product = client.post(
        "/api/v1/inventory",
        json={
            "store_id": store_a,
            "product_id": str(uuid.uuid4()),
            "available_quantity": 10,
        },
    )
    assert missing_product.status_code == 404

    # Negative available_quantity and threshold rejected
    neg_qty = client.post(
        "/api/v1/inventory",
        json={
            "store_id": store_a,
            "product_id": prod_a2,
            "available_quantity": -1,
        },
    )
    assert neg_qty.status_code == 422

    neg_threshold = client.post(
        "/api/v1/inventory",
        json={
            "store_id": store_a,
            "product_id": prod_a2,
            "available_quantity": 5,
            "low_stock_threshold": -3,
        },
    )
    assert neg_threshold.status_code == 422

    # Mismatched store_id query vs payload rejected
    mismatch = client.post(
        "/api/v1/inventory",
        params={"store_id": store_b},
        json={
            "store_id": store_a,
            "product_id": prod_a2,
            "available_quantity": 5,
        },
    )
    assert mismatch.status_code == 403


def test_list_retrieve_and_filter_inventory(
    client: TestClient,
    test_catalog: dict[str, uuid.UUID],
) -> None:
    store_a = str(test_catalog["store_a"])
    store_b = str(test_catalog["store_b"])
    prod_a2 = str(test_catalog["prod_a2"])
    prod_a3 = str(test_catalog["prod_a3"])
    prod_b1 = str(test_catalog["prod_b1"])

    # Create low_stock and out_of_stock items in Store A, plus one in Store B
    res_a2 = client.post(
        "/api/v1/inventory",
        json={
            "store_id": store_a,
            "product_id": prod_a2,
            "available_quantity": 3,
            "low_stock_threshold": 5,
        },
    )
    assert res_a2.status_code == 201
    assert res_a2.json()["stock_status"] == "low_stock"
    assert res_a2.json()["is_low_stock"] is True

    res_a3 = client.post(
        "/api/v1/inventory",
        json={
            "store_id": store_a,
            "product_id": prod_a3,
            "available_quantity": 0,
            "low_stock_threshold": 5,
        },
    )
    assert res_a3.status_code == 201
    assert res_a3.json()["stock_status"] == "out_of_stock"

    res_b1 = client.post(
        "/api/v1/inventory",
        json={
            "store_id": store_b,
            "product_id": prod_b1,
            "available_quantity": 40,
            "low_stock_threshold": 10,
        },
    )
    assert res_b1.status_code == 201

    # Pagination
    page_res = client.get(
        "/api/v1/inventory",
        params={"store_id": store_a, "page": 1, "page_size": 2},
    )
    assert page_res.status_code == 200
    page_data = page_res.json()
    assert page_data["total"] == 3
    assert page_data["total_pages"] == 2
    assert len(page_data["items"]) == 2
    assert all(item["store_id"] == store_a for item in page_data["items"])

    # Status filtering
    low_only = client.get(
        "/api/v1/inventory",
        params={"store_id": store_a, "stock_status": "low_stock"},
    )
    assert low_only.status_code == 200
    assert low_only.json()["total"] == 1
    assert low_only.json()["items"][0]["product_id"] == prod_a2

    out_only = client.get(
        "/api/v1/inventory",
        params={"store_id": store_a, "stock_status": "out_of_stock"},
    )
    assert out_only.status_code == 200
    assert out_only.json()["total"] == 1
    assert out_only.json()["items"][0]["product_id"] == prod_a3

    low_flag = client.get(
        "/api/v1/inventory",
        params={"store_id": store_a, "low_stock_only": "true"},
    )
    assert low_flag.status_code == 200
    assert low_flag.json()["total"] == 2

    # Retrieve by inventory_id and by product_id
    inv_a2_id = res_a2.json()["id"]
    by_id = client.get(f"/api/v1/inventory/{inv_a2_id}", params={"store_id": store_a})
    assert by_id.status_code == 200
    assert by_id.json()["id"] == inv_a2_id

    by_product = client.get(
        f"/api/v1/inventory/product/{prod_a2}",
        params={"store_id": store_a},
    )
    assert by_product.status_code == 200
    assert by_product.json()["id"] == inv_a2_id


def test_update_and_stock_adjustment_transactions(
    client: TestClient,
    test_catalog: dict[str, uuid.UUID],
) -> None:
    store_a = str(test_catalog["store_a"])
    prod_a1 = str(test_catalog["prod_a1"])

    inv = client.get(
        f"/api/v1/inventory/product/{prod_a1}",
        params={"store_id": store_a},
    )
    assert inv.status_code == 200
    inv_id = inv.json()["id"]

    # Direct threshold & quantity update
    direct = client.patch(
        f"/api/v1/inventory/{inv_id}",
        params={"store_id": store_a},
        json={"available_quantity": 12, "low_stock_threshold": 4},
    )
    assert direct.status_code == 200
    assert direct.json()["available_quantity"] == 12
    assert direct.json()["low_stock_threshold"] == 4
    assert direct.json()["stock_status"] == "in_stock"

    # Positive & negative atomic stock adjustments via quantity_delta
    restock = client.patch(
        f"/api/v1/inventory/{inv_id}",
        params={"store_id": store_a},
        json={"quantity_delta": 8},
    )
    assert restock.status_code == 200
    assert restock.json()["available_quantity"] == 20

    deduct = client.patch(
        f"/api/v1/inventory/{inv_id}",
        params={"store_id": store_a},
        json={"quantity_delta": -16},
    )
    assert deduct.status_code == 200
    assert deduct.json()["available_quantity"] == 4
    assert deduct.json()["stock_status"] == "low_stock"

    # Adjustment resulting in negative stock is rejected and rolled back
    over_deduct = client.patch(
        f"/api/v1/inventory/{inv_id}",
        params={"store_id": store_a},
        json={"quantity_delta": -10},
    )
    assert over_deduct.status_code == 400

    # Negative explicit available_quantity rejected
    neg_patch = client.patch(
        f"/api/v1/inventory/{inv_id}",
        params={"store_id": store_a},
        json={"available_quantity": -5},
    )
    assert neg_patch.status_code == 422

    # Ambiguous simultaneous available_quantity + quantity_delta rejected
    ambiguous = client.patch(
        f"/api/v1/inventory/{inv_id}",
        params={"store_id": store_a},
        json={"available_quantity": 5, "quantity_delta": 2},
    )
    assert ambiguous.status_code == 422

    # Verify PostgreSQL row remained at 4
    with Session(bind=get_engine()) as db:
        row = db.scalar(select(Inventory).where(Inventory.id == uuid.UUID(inv_id)))
        assert row is not None
        assert row.available_quantity == 4


def test_cross_store_inventory_access_prevention(
    client: TestClient,
    test_catalog: dict[str, uuid.UUID],
) -> None:
    store_a = str(test_catalog["store_a"])
    store_b = str(test_catalog["store_b"])
    prod_a1 = str(test_catalog["prod_a1"])

    inv_a = client.get(
        f"/api/v1/inventory/product/{prod_a1}",
        params={"store_id": store_a},
    )
    assert inv_a.status_code == 200
    inv_a_id = inv_a.json()["id"]

    # Store B cannot read or mutate Store A's inventory
    assert (
        client.get(f"/api/v1/inventory/{inv_a_id}", params={"store_id": store_b}).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/inventory/product/{prod_a1}",
            params={"store_id": store_b},
        ).status_code
        == 404
    )
    assert (
        client.patch(
            f"/api/v1/inventory/{inv_a_id}",
            params={"store_id": store_b},
            json={"quantity_delta": 50},
        ).status_code
        == 404
    )

    # Confirm Store B listing only shows Store B items
    list_b = client.get("/api/v1/inventory", params={"store_id": store_b})
    assert list_b.status_code == 200
    assert list_b.json()["total"] == 1
    assert all(item["store_id"] == store_b for item in list_b.json()["items"])

    # Confirm Store A inventory quantity was not altered
    verify_a = client.get(f"/api/v1/inventory/{inv_a_id}", params={"store_id": store_a})
    assert verify_a.status_code == 200
    assert verify_a.json()["available_quantity"] == 4
