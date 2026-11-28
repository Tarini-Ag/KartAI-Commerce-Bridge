"""Shared lookup dependencies and helpers for API v1 routes."""

from __future__ import annotations

import uuid

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.customer import Customer
from app.models.product import Product
from app.models.store import Store


def escape_like(value: str) -> str:
    """Escape SQL LIKE/ILIKE wildcard characters."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def get_store_or_404(db: Session, store_id: uuid.UUID) -> Store:
    """Return a Store by ID or raise 404."""
    store = db.scalar(select(Store).where(Store.id == store_id))
    if store is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Store not found.",
        )
    return store


def get_store_product_or_404(
    db: Session,
    store_id: uuid.UUID,
    product_id: uuid.UUID,
) -> Product:
    """Return a Product scoped to store_id or raise 404."""
    product = db.scalar(
        select(Product).where(
            Product.id == product_id,
            Product.store_id == store_id,
        )
    )
    if product is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found.",
        )
    return product


def get_store_customer_or_404(
    db: Session,
    store_id: uuid.UUID,
    customer_id: uuid.UUID,
) -> Customer:
    """Return a Customer scoped to store_id or raise 404."""
    customer = db.scalar(
        select(Customer).where(
            Customer.id == customer_id,
            Customer.store_id == store_id,
        )
    )
    if customer is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Customer not found.",
        )
    return customer
