"""Pydantic schemas for the buyer-facing Storefront Checkout API."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.customer import (
    clean_required_text,
    normalize_customer_email,
    normalize_customer_phone,
)
from app.schemas.order import OrderStatus


class StorefrontCheckoutItemRequest(BaseModel):
    """Buyer cart item; prices and product metadata are always resolved server-side."""

    model_config = ConfigDict(extra="ignore")

    product_id: uuid.UUID
    quantity: int = Field(..., gt=0, le=100_000)


class StorefrontCheckoutRequest(BaseModel):
    """Idempotent buyer checkout payload scoped server-side to the demo store."""

    model_config = ConfigDict(extra="ignore")

    checkout_token: uuid.UUID
    name: str = Field(..., min_length=1, max_length=255)
    phone: str = Field(..., min_length=1, max_length=32)
    email: str | None = Field(default=None, max_length=320)
    delivery_address: str = Field(..., min_length=1, max_length=1000)
    items: list[StorefrontCheckoutItemRequest] = Field(..., min_length=1, max_length=200)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return clean_required_text(value, "Buyer name")

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        normalized = normalize_customer_phone(value)
        if normalized is None:
            raise ValueError("Phone number cannot be blank.")
        return normalized

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str | None) -> str | None:
        return normalize_customer_email(value)

    @field_validator("delivery_address")
    @classmethod
    def validate_delivery_address(cls, value: str) -> str:
        return clean_required_text(value, "Delivery address")

    @model_validator(mode="after")
    def validate_unique_products(self) -> StorefrontCheckoutRequest:
        seen: set[uuid.UUID] = set()
        for item in self.items:
            if item.product_id in seen:
                raise ValueError("Cart items must not contain duplicate product IDs.")
            seen.add(item.product_id)
        return self


class StorefrontCheckoutItemResponse(BaseModel):
    """PII-free line item summary returned in checkout confirmations."""

    model_config = ConfigDict(from_attributes=True)

    product_id: uuid.UUID | None
    product_name: str
    sku: str
    unit_price: Decimal
    quantity: int
    line_total: Decimal


class StorefrontCheckoutResponse(BaseModel):
    """PII-free order confirmation returned after storefront checkout."""

    order_id: uuid.UUID
    order_number: str
    status: OrderStatus
    total_amount: Decimal
    currency: str
    placed_at: datetime
    items: list[StorefrontCheckoutItemResponse] = Field(default_factory=list)
