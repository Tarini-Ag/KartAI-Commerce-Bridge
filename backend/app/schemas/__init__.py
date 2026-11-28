"""Pydantic schemas package."""

from app.schemas.inventory import (
    InventoryCreate,
    InventoryListResponse,
    InventoryResponse,
    InventoryUpdate,
    StockStatus,
)
from app.schemas.product import (
    ProductCreate,
    ProductListResponse,
    ProductResponse,
    ProductUpdate,
)

__all__ = [
    "InventoryCreate",
    "InventoryListResponse",
    "InventoryResponse",
    "InventoryUpdate",
    "ProductCreate",
    "ProductListResponse",
    "ProductResponse",
    "ProductUpdate",
    "StockStatus",
]
