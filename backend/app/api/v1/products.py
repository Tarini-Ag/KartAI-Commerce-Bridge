"""Store-scoped Product Management API routes (v1)."""

from __future__ import annotations

import math
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import get_db
from app.models.product import Product
from app.models.store import Store
from app.schemas.product import (
    ProductCreate,
    ProductListResponse,
    ProductResponse,
    ProductUpdate,
)

router = APIRouter(prefix="/products", tags=["products"])


def _escape_like(value: str) -> str:
    """Escape SQL LIKE/ILIKE wildcard characters."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _get_store_or_404(db: Session, store_id: uuid.UUID) -> Store:
    store = db.scalar(select(Store).where(Store.id == store_id))
    if store is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Store not found.",
        )
    return store


def _get_store_product_or_404(
    db: Session,
    store_id: uuid.UUID,
    product_id: uuid.UUID,
) -> Product:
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


@router.post("", response_model=ProductResponse, status_code=status.HTTP_201_CREATED)
def create_product(
    payload: ProductCreate,
    store_id: uuid.UUID | None = Query(
        default=None,
        description="Optional store UUID; if provided, must match payload.store_id.",
    ),
    db: Session = Depends(get_db),
) -> Product:
    """Create a new product scoped to the specified store."""
    if store_id is not None and store_id != payload.store_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cross-store product creation is forbidden.",
        )

    _get_store_or_404(db, payload.store_id)

    existing = db.scalar(
        select(Product.id).where(
            Product.store_id == payload.store_id,
            Product.sku == payload.sku,
        )
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A product with this SKU already exists in this store.",
        )

    product = Product(
        store_id=payload.store_id,
        name=payload.name,
        description=payload.description,
        sku=payload.sku,
        category=payload.category,
        price=payload.price,
        currency=payload.currency,
        is_active=payload.is_active,
    )
    db.add(product)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A product with this SKU already exists in this store.",
        ) from exc

    db.refresh(product)
    return product


@router.get("", response_model=ProductListResponse)
def list_products(
    store_id: uuid.UUID = Query(..., description="Store UUID scoping this query."),
    search: str | None = Query(
        default=None,
        min_length=1,
        max_length=255,
        description="Case-insensitive substring match against product name.",
    ),
    category: str | None = Query(
        default=None,
        min_length=1,
        max_length=120,
        description="Case-insensitive exact filter by product category.",
    ),
    is_active: bool | None = Query(
        default=None,
        description="Optional filter by active/inactive status.",
    ),
    page: int = Query(default=1, ge=1, description="1-based page number."),
    page_size: int = Query(default=20, ge=1, le=100, description="Items per page."),
    db: Session = Depends(get_db),
) -> ProductListResponse:
    """List paginated products belonging to a store with optional filters."""
    _get_store_or_404(db, store_id)

    filters = [Product.store_id == store_id]
    if search is not None and search.strip():
        escaped = _escape_like(search.strip())
        filters.append(Product.name.ilike(f"%{escaped}%", escape="\\"))
    if category is not None and category.strip():
        filters.append(func.lower(Product.category) == category.strip().lower())
    if is_active is not None:
        filters.append(Product.is_active.is_(is_active))

    total = db.scalar(select(func.count()).select_from(Product).where(*filters)) or 0
    total_pages = math.ceil(total / page_size) if total > 0 else 0

    stmt = (
        select(Product)
        .where(*filters)
        .order_by(Product.created_at.desc(), Product.id.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items = list(db.scalars(stmt).all())

    return ProductListResponse(
        items=[ProductResponse.model_validate(item) for item in items],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get("/{product_id}", response_model=ProductResponse)
def get_product(
    product_id: uuid.UUID,
    store_id: uuid.UUID = Query(..., description="Store UUID scoping this query."),
    db: Session = Depends(get_db),
) -> Product:
    """Retrieve a single product belonging to the specified store."""
    return _get_store_product_or_404(db, store_id, product_id)


@router.patch("/{product_id}", response_model=ProductResponse)
def update_product(
    product_id: uuid.UUID,
    payload: ProductUpdate,
    store_id: uuid.UUID = Query(..., description="Store UUID scoping this update."),
    db: Session = Depends(get_db),
) -> Product:
    """Partially update an existing product belonging to the specified store."""
    product = _get_store_product_or_404(db, store_id, product_id)

    if "sku" in payload.model_fields_set and payload.sku is not None and payload.sku != product.sku:
        duplicate = db.scalar(
            select(Product.id).where(
                Product.store_id == store_id,
                Product.sku == payload.sku,
                Product.id != product.id,
            )
        )
        if duplicate is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A product with this SKU already exists in this store.",
            )

    for field_name in payload.model_fields_set:
        setattr(product, field_name, getattr(payload, field_name))

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A product with this SKU already exists in this store.",
        ) from exc

    db.refresh(product)
    return product


@router.delete("/{product_id}", response_model=ProductResponse)
def deactivate_product(
    product_id: uuid.UUID,
    store_id: uuid.UUID = Query(..., description="Store UUID scoping this deactivation."),
    db: Session = Depends(get_db),
) -> Product:
    """Soft-delete (deactivate) a product without removing historical records."""
    product = _get_store_product_or_404(db, store_id, product_id)
    if product.is_active:
        product.is_active = False
        db.commit()
        db.refresh(product)
    return product
