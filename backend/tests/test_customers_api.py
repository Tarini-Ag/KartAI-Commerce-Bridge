"""Integration tests for Customer Management API against PostgreSQL."""

from __future__ import annotations

import uuid
from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_engine
from app.main import app
from app.models.customer import Customer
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
            name=f"Cust Seller {suffix}",
            email=f"cust-seller-{suffix}@kartai.local",
            status="active",
        )
        db.add(seller)
        db.flush()

        store_a = Store(
            seller_id=seller.id,
            name=f"Cust Store A {suffix}",
            slug=f"cust-store-a-{suffix}",
            default_currency="INR",
        )
        store_b = Store(
            seller_id=seller.id,
            name=f"Cust Store B {suffix}",
            slug=f"cust-store-b-{suffix}",
            default_currency="USD",
        )
        db.add_all([store_a, store_b])
        db.commit()

        data = {
            "seller_id": seller.id,
            "store_a": store_a.id,
            "store_b": store_b.id,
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


def test_create_customer_and_normalization(
    client: TestClient,
    test_stores: dict[str, uuid.UUID],
) -> None:
    store_a = str(test_stores["store_a"])
    response = client.post(
        "/api/v1/customers",
        json={
            "store_id": store_a,
            "name": "  Aarav Mehta  ",
            "phone": "+91 98765-43210",
            "email": "  Aarav.Mehta@Example.COM ",
            "whatsapp_id": "919876543210",
            "metadata_json": {"tier": "vip"},
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["store_id"] == store_a
    assert body["name"] == "Aarav Mehta"
    assert body["phone"] == "+919876543210"
    assert body["email"] == "aarav.mehta@example.com"
    assert body["whatsapp_id"] == "919876543210"
    assert body["metadata_json"] == {"tier": "vip"}


def test_duplicate_phone_and_email_within_store(
    client: TestClient,
    test_stores: dict[str, uuid.UUID],
) -> None:
    store_a = str(test_stores["store_a"])

    # Duplicate phone even with spaces/parentheses formatting
    dup_phone = client.post(
        "/api/v1/customers",
        json={
            "store_id": store_a,
            "name": "Duplicate Phone",
            "phone": "+91 (98765) 43210",
            "email": "other-email@example.com",
        },
    )
    assert dup_phone.status_code == 409

    # Duplicate email even with different casing
    dup_email = client.post(
        "/api/v1/customers",
        json={
            "store_id": store_a,
            "name": "Duplicate Email",
            "phone": "+919811111111",
            "email": "AARAV.MEHTA@example.com",
        },
    )
    assert dup_email.status_code == 409


def test_same_phone_and_email_allowed_across_different_stores(
    client: TestClient,
    test_stores: dict[str, uuid.UUID],
) -> None:
    store_b = str(test_stores["store_b"])
    response = client.post(
        "/api/v1/customers",
        json={
            "store_id": store_b,
            "name": "Aarav in Store B",
            "phone": "+919876543210",
            "email": "aarav.mehta@example.com",
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["store_id"] == store_b


def test_invalid_customer_payload_validation(
    client: TestClient,
    test_stores: dict[str, uuid.UUID],
) -> None:
    store_a = str(test_stores["store_a"])

    # Empty profile without name or identifiers
    empty_profile = client.post(
        "/api/v1/customers",
        json={"store_id": store_a},
    )
    assert empty_profile.status_code == 422

    # Invalid phone format
    bad_phone = client.post(
        "/api/v1/customers",
        json={
            "store_id": store_a,
            "name": "Bad Phone",
            "phone": "abc-123",
        },
    )
    assert bad_phone.status_code == 422

    # Invalid email format
    bad_email = client.post(
        "/api/v1/customers",
        json={
            "store_id": store_a,
            "name": "Bad Email",
            "email": "not-an-email",
        },
    )
    assert bad_email.status_code == 422


def test_list_customers_pagination_and_search_filters(
    client: TestClient,
    test_stores: dict[str, uuid.UUID],
) -> None:
    store_a = str(test_stores["store_a"])
    store_b = str(test_stores["store_b"])

    extra_customers = [
        {
            "store_id": store_a,
            "name": "Priya Sharma",
            "phone": "+919900000001",
            "email": "priya.sharma@example.com",
            "instagram_id": "ig_priya_1",
        },
        {
            "store_id": store_a,
            "name": "Rohan Kapoor",
            "phone": "+919900000002",
            "email": "rohan.kapoor@example.com",
        },
    ]
    for item in extra_customers:
        res = client.post("/api/v1/customers", json=item)
        assert res.status_code == 201, res.text

    # Pagination
    page_res = client.get(
        "/api/v1/customers",
        params={"store_id": store_a, "page": 1, "page_size": 2},
    )
    assert page_res.status_code == 200
    page_data = page_res.json()
    assert page_data["total"] == 3
    assert page_data["total_pages"] == 2
    assert len(page_data["items"]) == 2
    assert all(c["store_id"] == store_a for c in page_data["items"])

    # Unified search by name, phone, or email
    by_name = client.get(
        "/api/v1/customers",
        params={"store_id": store_a, "search": "priya"},
    )
    assert by_name.status_code == 200
    assert by_name.json()["total"] == 1
    assert by_name.json()["items"][0]["name"] == "Priya Sharma"

    by_phone = client.get(
        "/api/v1/customers",
        params={"store_id": store_a, "phone": "9900000002"},
    )
    assert by_phone.status_code == 200
    assert by_phone.json()["total"] == 1
    assert by_phone.json()["items"][0]["name"] == "Rohan Kapoor"

    by_email = client.get(
        "/api/v1/customers",
        params={"store_id": store_a, "email": "rohan.kapoor"},
    )
    assert by_email.status_code == 200
    assert by_email.json()["total"] == 1

    # Store B listing must not expose Store A customers
    list_b = client.get("/api/v1/customers", params={"store_id": store_b})
    assert list_b.status_code == 200
    assert list_b.json()["total"] == 1
    assert all(c["store_id"] == store_b for c in list_b.json()["items"])


def test_retrieve_update_and_delete_protection(
    client: TestClient,
    test_stores: dict[str, uuid.UUID],
) -> None:
    store_a = str(test_stores["store_a"])

    created = client.post(
        "/api/v1/customers",
        json={
            "store_id": store_a,
            "name": "Neha Verma",
            "phone": "+919900000003",
            "email": "neha.verma@example.com",
        },
    )
    assert created.status_code == 201
    customer_id = created.json()["id"]

    # Retrieve
    fetched = client.get(
        f"/api/v1/customers/{customer_id}",
        params={"store_id": store_a},
    )
    assert fetched.status_code == 200
    assert fetched.json()["name"] == "Neha Verma"

    # Partial update
    updated = client.patch(
        f"/api/v1/customers/{customer_id}",
        params={"store_id": store_a},
        json={"name": "Neha Verma Singh", "phone": "+91 99000-00004"},
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "Neha Verma Singh"
    assert updated.json()["phone"] == "+919900000004"

    # PATCH duplicate phone check against existing customer in same store
    dup_patch_phone = client.patch(
        f"/api/v1/customers/{customer_id}",
        params={"store_id": store_a},
        json={"phone": "+919876543210"},
    )
    assert dup_patch_phone.status_code == 409

    # PATCH duplicate email check against existing customer in same store
    dup_patch_email = client.patch(
        f"/api/v1/customers/{customer_id}",
        params={"store_id": store_a},
        json={"email": "PRIYA.SHARMA@example.com"},
    )
    assert dup_patch_email.status_code == 409

    # Empty PATCH rejected
    empty_patch = client.patch(
        f"/api/v1/customers/{customer_id}",
        params={"store_id": store_a},
        json={},
    )
    assert empty_patch.status_code == 422

    # DELETE refuses physical deletion and preserves customer record in PostgreSQL
    deleted = client.delete(
        f"/api/v1/customers/{customer_id}",
        params={"store_id": store_a},
    )
    assert deleted.status_code == 409

    with Session(bind=get_engine()) as db:
        row = db.scalar(select(Customer).where(Customer.id == uuid.UUID(customer_id)))
        assert row is not None
        assert row.name == "Neha Verma Singh"


def test_cross_store_customer_access_prevention(
    client: TestClient,
    test_stores: dict[str, uuid.UUID],
) -> None:
    store_a = str(test_stores["store_a"])
    store_b = str(test_stores["store_b"])

    created = client.post(
        "/api/v1/customers",
        json={
            "store_id": store_a,
            "name": "Store A Exclusive Customer",
            "phone": "+919900000099",
        },
    )
    assert created.status_code == 201
    customer_id = created.json()["id"]

    # Store B cannot retrieve, update, or delete Store A's customer
    assert (
        client.get(
            f"/api/v1/customers/{customer_id}",
            params={"store_id": store_b},
        ).status_code
        == 404
    )
    assert (
        client.patch(
            f"/api/v1/customers/{customer_id}",
            params={"store_id": store_b},
            json={"name": "Hijacked Customer"},
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/api/v1/customers/{customer_id}",
            params={"store_id": store_b},
        ).status_code
        == 404
    )

    # Mismatched query store_id on POST rejected with 403
    mismatch = client.post(
        "/api/v1/customers",
        params={"store_id": store_b},
        json={
            "store_id": store_a,
            "name": "Mismatched Customer",
            "phone": "+919900000088",
        },
    )
    assert mismatch.status_code == 403

    # Verify Store A customer remained intact
    verify_a = client.get(
        f"/api/v1/customers/{customer_id}",
        params={"store_id": store_a},
    )
    assert verify_a.status_code == 200
    assert verify_a.json()["name"] == "Store A Exclusive Customer"
