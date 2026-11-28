"""Pydantic schemas for the shared AI Assistant business tool layer."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.order import OrderStatus

AssistantRole = Literal["buyer", "seller"]
StockAvailabilityStatus = Literal["in_stock", "low_stock", "out_of_stock", "untracked"]
InventoryAlertStatus = Literal["low_stock", "out_of_stock"]


class AssistantContext(BaseModel):
    """Trusted server-side execution context bound outside LLM tool arguments."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    store_id: uuid.UUID
    role: AssistantRole
    customer_id: uuid.UUID | None = None


class SearchProductsInput(BaseModel):
    """Input schema for buyer product discovery."""

    model_config = ConfigDict(extra="forbid")

    query: str | None = Field(
        default=None,
        min_length=1,
        max_length=255,
        description="Optional keyword matched against product name or category.",
    )
    category: str | None = Field(
        default=None,
        min_length=1,
        max_length=120,
        description="Optional exact category filter (case-insensitive).",
    )
    min_price: Decimal | None = Field(
        default=None,
        ge=Decimal("0.00"),
        max_digits=12,
        decimal_places=2,
    )
    max_price: Decimal | None = Field(
        default=None,
        ge=Decimal("0.00"),
        max_digits=12,
        decimal_places=2,
    )
    limit: int = Field(default=10, ge=1, le=50)
    offset: int = Field(default=0, ge=0)

    @field_validator("query", "category")
    @classmethod
    def clean_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @model_validator(mode="after")
    def validate_price_range(self) -> SearchProductsInput:
        if (
            self.min_price is not None
            and self.max_price is not None
            and self.min_price > self.max_price
        ):
            raise ValueError("min_price cannot exceed max_price.")
        return self


class ProductSearchItem(BaseModel):
    """Single active product result with current stock availability."""

    product_id: uuid.UUID
    name: str
    description: str | None
    sku: str
    category: str | None
    price: Decimal
    currency: str
    available_quantity: int | None
    stock_status: StockAvailabilityStatus


class SearchProductsOutput(BaseModel):
    """Paginated buyer product search response."""

    store_id: uuid.UUID
    total: int
    limit: int
    offset: int
    items: list[ProductSearchItem]


class CheckStockInput(BaseModel):
    """Input schema for checking stock availability of a store product."""

    model_config = ConfigDict(extra="forbid")

    product_id: uuid.UUID


class CheckStockOutput(BaseModel):
    """Read-only product stock availability response."""

    store_id: uuid.UUID
    product_id: uuid.UUID
    product_name: str
    sku: str
    is_active: bool
    available_quantity: int | None
    low_stock_threshold: int | None
    is_low_stock: bool | None
    stock_status: StockAvailabilityStatus


class TrackOrderInput(BaseModel):
    """Input schema for buyer order tracking by order ID or order number."""

    model_config = ConfigDict(extra="forbid")

    order_id: uuid.UUID | None = None
    order_number: str | None = Field(default=None, min_length=1, max_length=64)

    @field_validator("order_number")
    @classmethod
    def clean_order_number(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("order_number cannot be blank.")
        return cleaned

    @model_validator(mode="after")
    def validate_identifier_present(self) -> TrackOrderInput:
        if self.order_id is None and self.order_number is None:
            raise ValueError("Either order_id or order_number must be provided.")
        return self


class TrackedOrderItem(BaseModel):
    """Concise line-item summary for tracked orders."""

    product_id: uuid.UUID | None
    product_name: str
    sku: str
    unit_price: Decimal
    quantity: int
    line_total: Decimal


class TrackOrderOutput(BaseModel):
    """Buyer order tracking response scoped to store and customer."""

    store_id: uuid.UUID
    order_id: uuid.UUID
    order_number: str
    status: OrderStatus
    placed_at: datetime
    total_amount: Decimal
    currency: str
    items: list[TrackedOrderItem]


class GetTodaysOrdersInput(BaseModel):
    """Input schema for retrieving today's orders in the store's timezone."""

    model_config = ConfigDict(extra="forbid")

    status: OrderStatus | None = None
    limit: int = Field(default=50, ge=1, le=200)


class OrderSummaryItem(BaseModel):
    """Concise seller-facing order summary."""

    order_id: uuid.UUID
    order_number: str
    customer_id: uuid.UUID
    status: OrderStatus
    total_amount: Decimal
    currency: str
    item_count: int
    placed_at: datetime


class GetTodaysOrdersOutput(BaseModel):
    """Seller response for orders placed on the store's current calendar day."""

    store_id: uuid.UUID
    store_timezone: str
    local_date: date
    total_orders: int
    orders: list[OrderSummaryItem]


class GetSalesSummaryInput(BaseModel):
    """Input schema for store sales summary across an optional local date range."""

    model_config = ConfigDict(extra="forbid")

    start_date: date | None = None
    end_date: date | None = None

    @model_validator(mode="after")
    def validate_date_range(self) -> GetSalesSummaryInput:
        if (
            self.start_date is not None
            and self.end_date is not None
            and self.start_date > self.end_date
        ):
            raise ValueError("start_date cannot be after end_date.")
        return self


class CurrencySalesBreakdown(BaseModel):
    """Sales revenue and order count grouped by currency."""

    currency: str
    order_count: int
    total_sales: Decimal


class GetSalesSummaryOutput(BaseModel):
    """Seller sales metrics calculated strictly from persisted orders."""

    store_id: uuid.UUID
    store_timezone: str
    start_date: date | None
    end_date: date | None
    counted_statuses: list[str]
    excluded_statuses: list[str]
    total_orders_matched: int
    successful_order_count: int
    pending_order_count: int
    cancelled_or_refunded_count: int
    sales_by_currency: list[CurrencySalesBreakdown]


class GetLowStockProductsInput(BaseModel):
    """Input schema for listing store products at or below low-stock threshold."""

    model_config = ConfigDict(extra="forbid")

    limit: int = Field(default=50, ge=1, le=200)
    include_inactive: bool = False


class LowStockProductItem(BaseModel):
    """Low-stock or out-of-stock product details."""

    product_id: uuid.UUID
    name: str
    sku: str
    is_active: bool
    available_quantity: int
    low_stock_threshold: int
    stock_status: InventoryAlertStatus


class GetLowStockProductsOutput(BaseModel):
    """Seller response listing low-stock products in the store."""

    store_id: uuid.UUID
    total: int
    items: list[LowStockProductItem]
