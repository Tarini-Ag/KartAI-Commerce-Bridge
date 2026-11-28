"""Pydantic schemas for Order Management API."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

OrderStatus = Literal[
    "pending",
    "confirmed",
    "paid",
    "fulfilled",
    "cancelled",
    "refunded",
]


def _clean_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


class OrderItemCreate(BaseModel):
    """Line item request payload; prices are always resolved server-side."""

    product_id: uuid.UUID
    quantity: int = Field(..., gt=0, le=100_000)


class OrderCreate(BaseModel):
    """Request schema to create a store-scoped order."""

    store_id: uuid.UUID
    customer_id: uuid.UUID
    channel_id: uuid.UUID | None = None
    conversation_id: uuid.UUID | None = None
    order_number: str | None = Field(default=None, min_length=1, max_length=64)
    notes: str | None = Field(default=None, max_length=5000)
    items: list[OrderItemCreate] = Field(..., min_length=1, max_length=200)

    @field_validator("order_number", "notes")
    @classmethod
    def validate_optional_text(cls, value: str | None) -> str | None:
        return _clean_optional_text(value)


class OrderUpdate(BaseModel):
    """Request schema to update allowed order fields (status and notes only)."""

    status: OrderStatus | None = None
    notes: str | None = Field(default=None, max_length=5000)

    @field_validator("notes")
    @classmethod
    def validate_notes(cls, value: str | None) -> str | None:
        return _clean_optional_text(value)

    @model_validator(mode="after")
    def validate_update_payload(self) -> OrderUpdate:
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided for update.")
        if "status" in self.model_fields_set and self.status is None:
            raise ValueError("status cannot be null.")
        return self


class OrderItemResponse(BaseModel):
    """Serialized order line item with purchase-time snapshot fields."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    store_id: uuid.UUID
    order_id: uuid.UUID
    product_id: uuid.UUID | None
    product_name: str
    sku: str
    unit_price: Decimal
    quantity: int
    line_total: Decimal
    created_at: datetime
    updated_at: datetime


class OrderResponse(BaseModel):
    """Serialized order response including line items."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    store_id: uuid.UUID
    customer_id: uuid.UUID
    channel_id: uuid.UUID | None
    conversation_id: uuid.UUID | None
    order_number: str
    status: OrderStatus
    total_amount: Decimal
    currency: str
    notes: str | None
    placed_at: datetime
    created_at: datetime
    updated_at: datetime
    items: list[OrderItemResponse] = Field(default_factory=list)


class OrderListResponse(BaseModel):
    """Paginated list of store orders."""

    items: list[OrderResponse]
    total: int
    page: int
    page_size: int
    total_pages: int
