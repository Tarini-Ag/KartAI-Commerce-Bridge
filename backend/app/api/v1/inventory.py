"""Store-scoped Inventory Management API routes (v1)."""

from __future__ import annotations

import math
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.v1.deps import get_store_or_404, get_store_product_or_404
from app.db import get_db
from app.models.inventory import Inventory
from app.schemas.inventory import (
    InventoryCreate,
    InventoryListResponse,
    InventoryResponse,
    InventoryUpdate,
    StockStatus,
)

router = APIRouter(prefix="/inventory", tags=["inventory"])


def _get_store_inventory_or_404(
    db: Session,
    store_id: uuid.UUID,
    inventory_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> Inventory:
    stmt = select(Inventory).where(
        Inventory.id == inventory_id,
        Inventory.store_id == store_id,
    )
    if for_update:
        stmt = stmt.with_for_update()

    inventory = db.scalar(stmt)
    if inventory is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Inventory record not found.",
        )
    return inventory


@router.post("", response_model=InventoryResponse, status_code=status.HTTP_201_CREATED)
def create_inventory(
    payload: InventoryCreate,
    store_id: uuid.UUID | None = Query(
        default=None,
        description="Optional store UUID; if provided, must match payload.store_id.",
    ),
    db: Session = Depends(get_db),
) -> Inventory:
    """Create an inventory record for a store-owned product."""
    if store_id is not None and store_id != payload.store_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cross-store inventory creation is forbidden.",
        )

    get_store_or_404(db, payload.store_id)
    get_store_product_or_404(db, payload.store_id, payload.product_id)

    existing = db.scalar(
        select(Inventory.id).where(
            Inventory.store_id == payload.store_id,
            Inventory.product_id == payload.product_id,
        )
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Inventory record already exists for this product in this store.",
        )

    inventory = Inventory(
        store_id=payload.store_id,
        product_id=payload.product_id,
        available_quantity=payload.available_quantity,
        low_stock_threshold=payload.low_stock_threshold,
    )
    db.add(inventory)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Inventory record already exists for this product in this store.",
        ) from exc

    db.refresh(inventory)
    return inventory


@router.get("", response_model=InventoryListResponse)
def list_inventory(
    store_id: uuid.UUID = Query(..., description="Store UUID scoping this query."),
    stock_status: StockStatus | None = Query(
        default=None,
        description="Filter by derived stock status: out_of_stock, low_stock, or in_stock.",
    ),
    low_stock_only: bool | None = Query(
        default=None,
        description="When true, return items at or below low_stock_threshold.",
    ),
    product_id: uuid.UUID | None = Query(
        default=None,
        description="Optional filter by product UUID within the store.",
    ),
    page: int = Query(default=1, ge=1, description="1-based page number."),
    page_size: int = Query(default=20, ge=1, le=100, description="Items per page."),
    db: Session = Depends(get_db),
) -> InventoryListResponse:
    """List paginated inventory records for a store with stock-status filtering."""
    get_store_or_404(db, store_id)

    filters = [Inventory.store_id == store_id]
    if product_id is not None:
        filters.append(Inventory.product_id == product_id)
    if stock_status == "out_of_stock":
        filters.append(Inventory.available_quantity == 0)
    elif stock_status == "low_stock":
        filters.append(Inventory.available_quantity > 0)
        filters.append(Inventory.available_quantity <= Inventory.low_stock_threshold)
    elif stock_status == "in_stock":
        filters.append(Inventory.available_quantity > Inventory.low_stock_threshold)

    if low_stock_only is True:
        filters.append(Inventory.available_quantity <= Inventory.low_stock_threshold)
    elif low_stock_only is False:
        filters.append(Inventory.available_quantity > Inventory.low_stock_threshold)

    total = db.scalar(select(func.count()).select_from(Inventory).where(*filters)) or 0
    total_pages = math.ceil(total / page_size) if total > 0 else 0

    stmt = (
        select(Inventory)
        .where(*filters)
        .order_by(Inventory.created_at.desc(), Inventory.id.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items = list(db.scalars(stmt).all())

    return InventoryListResponse(
        items=[InventoryResponse.model_validate(item) for item in items],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get("/product/{product_id}", response_model=InventoryResponse)
def get_inventory_by_product(
    product_id: uuid.UUID,
    store_id: uuid.UUID = Query(..., description="Store UUID scoping this query."),
    db: Session = Depends(get_db),
) -> Inventory:
    """Retrieve the inventory record for a specific product within a store."""
    inventory = db.scalar(
        select(Inventory).where(
            Inventory.store_id == store_id,
            Inventory.product_id == product_id,
        )
    )
    if inventory is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Inventory record not found for this product.",
        )
    return inventory


@router.get("/{inventory_id}", response_model=InventoryResponse)
def get_inventory(
    inventory_id: uuid.UUID,
    store_id: uuid.UUID = Query(..., description="Store UUID scoping this query."),
    db: Session = Depends(get_db),
) -> Inventory:
    """Retrieve a single inventory record scoped to the specified store."""
    return _get_store_inventory_or_404(db, store_id, inventory_id)


@router.patch("/{inventory_id}", response_model=InventoryResponse)
def update_inventory(
    inventory_id: uuid.UUID,
    payload: InventoryUpdate,
    store_id: uuid.UUID = Query(..., description="Store UUID scoping this update."),
    db: Session = Depends(get_db),
) -> Inventory:
    """Update inventory levels or perform an atomic row-locked stock adjustment."""
    try:
        inventory = _get_store_inventory_or_404(
            db,
            store_id,
            inventory_id,
            for_update=True,
        )

        if "available_quantity" in payload.model_fields_set and payload.available_quantity is not None:
            inventory.available_quantity = payload.available_quantity

        if "quantity_delta" in payload.model_fields_set and payload.quantity_delta is not None:
            adjusted_quantity = inventory.available_quantity + payload.quantity_delta
            if adjusted_quantity < 0:
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Stock adjustment would result in negative inventory.",
                )
            inventory.available_quantity = adjusted_quantity

        if "low_stock_threshold" in payload.model_fields_set and payload.low_stock_threshold is not None:
            inventory.low_stock_threshold = payload.low_stock_threshold

        db.commit()
    except HTTPException:
        raise
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid inventory update.",
        ) from exc

    db.refresh(inventory)
    return inventory
