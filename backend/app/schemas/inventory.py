"""Pydantic schemas for Inventory Management API."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator

StockStatus = Literal["out_of_stock", "low_stock", "in_stock"]


class InventoryCreate(BaseModel):
    """Request schema to initialize inventory for a store-owned product."""

    store_id: uuid.UUID
    product_id: uuid.UUID
    available_quantity: int = Field(default=0, ge=0)
    low_stock_threshold: int = Field(default=5, ge=0)


class InventoryUpdate(BaseModel):
    """Request schema for inventory updates and relative stock adjustments."""

    available_quantity: int | None = Field(default=None, ge=0)
    quantity_delta: int | None = Field(default=None)
    low_stock_threshold: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def validate_update_payload(self) -> InventoryUpdate:
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided for update.")
        for field_name in ("available_quantity", "quantity_delta", "low_stock_threshold"):
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null.")
        if (
            "available_quantity" in self.model_fields_set
            and "quantity_delta" in self.model_fields_set
        ):
            raise ValueError(
                "Provide either available_quantity or quantity_delta, not both."
            )
        return self


class InventoryResponse(BaseModel):
    """Serialized inventory response aligned with the Inventory ORM model."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    store_id: uuid.UUID
    product_id: uuid.UUID
    available_quantity: int
    low_stock_threshold: int
    created_at: datetime
    updated_at: datetime

    @computed_field
    @property
    def is_low_stock(self) -> bool:
        """Whether current available stock is at or below the low-stock threshold."""
        return self.available_quantity <= self.low_stock_threshold

    @computed_field
    @property
    def stock_status(self) -> StockStatus:
        """Derived stock availability status."""
        if self.available_quantity == 0:
            return "out_of_stock"
        if self.available_quantity <= self.low_stock_threshold:
            return "low_stock"
        return "in_stock"


class InventoryListResponse(BaseModel):
    """Paginated list of store inventory records."""

    items: list[InventoryResponse]
    total: int
    page: int
    page_size: int
    total_pages: int
