"""Tests for idempotent local demo store seeding and GET /api/v1/demo-store."""

from __future__ import annotations

import uuid
from typing import Any
from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.db import get_engine
from app.main import app
from app.models.seller import Seller
from app.models.store import Store
from scripts.seed_demo_store import (
    DEMO_SELLER_EMAIL,
    DEMO_STORE_SLUG,
    ensure_demo_seller_and_store,
)


@pytest.fixture(scope="module")
def seeded_demo() -> Generator[dict[str, Any], None, None]:
    """Ensure the demo seller and store exist and verify idempotency cleanly."""
    engine = get_engine()
    with Session(bind=engine, expire_on_commit=False) as db:
        pre_seller = db.scalar(select(Seller).where(Seller.email == DEMO_SELLER_EMAIL))
        pre_store = db.scalar(select(Store).where(Store.slug == DEMO_STORE_SLUG))

        first = ensure_demo_seller_and_store(db)
        second = ensure_demo_seller_and_store(db)

        assert first.seller_id == second.seller_id
        assert first.store_id == second.store_id
        assert second.seller_created is False
        assert second.store_created is False

        seller_count = db.scalar(
            select(func.count()).select_from(Seller).where(Seller.email == DEMO_SELLER_EMAIL)
        )
        store_count = db.scalar(
            select(func.count()).select_from(Store).where(Store.slug == DEMO_STORE_SLUG)
        )
        assert seller_count == 1
        assert store_count == 1

        ids = {
            "seller_id": uuid.UUID(first.seller_id),
            "store_id": uuid.UUID(first.store_id),
            "existed_before": pre_seller is not None or pre_store is not None,
        }

    try:
        yield ids
    finally:
        if not ids["existed_before"]:
            with Session(bind=engine) as db:
                db.execute(delete(Store).where(Store.id == ids["store_id"]))
                db.execute(delete(Seller).where(Seller.id == ids["seller_id"]))
                db.commit()


def test_demo_store_endpoint_requires_explicit_dev_config(
    monkeypatch: pytest.MonkeyPatch,
    seeded_demo: dict[str, Any],
) -> None:
    client = TestClient(app)

    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("ENABLE_DEMO_STORE", "false")
    monkeypatch.setenv("DEMO_STORE_ID", str(seeded_demo["store_id"]))
    assert client.get("/api/v1/demo-store").status_code == 404

    monkeypatch.setenv("ENABLE_DEMO_STORE", "true")
    monkeypatch.setenv("APP_ENV", "production")
    assert client.get("/api/v1/demo-store").status_code == 404

    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DEMO_STORE_ID", "")
    assert client.get("/api/v1/demo-store").status_code == 404

    monkeypatch.setenv("DEMO_STORE_ID", str(seeded_demo["store_id"]))
    res = client.get("/api/v1/demo-store")
    assert res.status_code == 200
    body = res.json()
    assert body["store_id"] == str(seeded_demo["store_id"])
    assert body["slug"] == DEMO_STORE_SLUG
    assert body["name"] == "KartAI Demo Store"
    assert "database" not in body
    assert "email" not in body
