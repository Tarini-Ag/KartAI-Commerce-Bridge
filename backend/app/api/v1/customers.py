"""Store-scoped Customer Management API routes (v1)."""

from __future__ import annotations

import math
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.v1.deps import escape_like, get_store_or_404
from app.db import get_db
from app.models.customer import Customer
from app.schemas.customer import (
    CustomerCreate,
    CustomerListResponse,
    CustomerResponse,
    CustomerUpdate,
)

router = APIRouter(prefix="/customers", tags=["customers"])


def _get_store_customer_or_404(
    db: Session,
    store_id: uuid.UUID,
    customer_id: uuid.UUID,
) -> Customer:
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


def _ensure_unique_customer_identifiers(
    db: Session,
    *,
    store_id: uuid.UUID,
    phone: str | None,
    email: str | None,
    whatsapp_id: str | None,
    instagram_id: str | None,
    exclude_customer_id: uuid.UUID | None = None,
) -> None:
    """Prevent duplicate phone, email, whatsapp_id, or instagram_id within a store."""
    checks: list[tuple[Any, str]] = []
    if phone is not None:
        checks.append(
            (Customer.phone == phone, "A customer with this phone number already exists in this store.")
        )
    if email is not None:
        checks.append(
            (
                func.lower(Customer.email) == email.lower(),
                "A customer with this email address already exists in this store.",
            )
        )
    if whatsapp_id is not None:
        checks.append(
            (
                Customer.whatsapp_id == whatsapp_id,
                "A customer with this WhatsApp ID already exists in this store.",
            )
        )
    if instagram_id is not None:
        checks.append(
            (
                Customer.instagram_id == instagram_id,
                "A customer with this Instagram ID already exists in this store.",
            )
        )

    for condition, error_detail in checks:
        stmt = select(Customer.id).where(Customer.store_id == store_id, condition)
        if exclude_customer_id is not None:
            stmt = stmt.where(Customer.id != exclude_customer_id)
        if db.scalar(stmt) is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=error_detail,
            )


@router.post("", response_model=CustomerResponse, status_code=status.HTTP_201_CREATED)
def create_customer(
    payload: CustomerCreate,
    store_id: uuid.UUID | None = Query(
        default=None,
        description="Optional store UUID; if provided, must match payload.store_id.",
    ),
    db: Session = Depends(get_db),
) -> Customer:
    """Create a new customer scoped to the specified store."""
    if store_id is not None and store_id != payload.store_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cross-store customer creation is forbidden.",
        )

    get_store_or_404(db, payload.store_id)

    _ensure_unique_customer_identifiers(
        db,
        store_id=payload.store_id,
        phone=payload.phone,
        email=payload.email,
        whatsapp_id=payload.whatsapp_id,
        instagram_id=payload.instagram_id,
    )

    customer = Customer(
        store_id=payload.store_id,
        name=payload.name,
        phone=payload.phone,
        email=payload.email,
        whatsapp_id=payload.whatsapp_id,
        instagram_id=payload.instagram_id,
        metadata_json=payload.metadata_json,
    )
    db.add(customer)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A customer with duplicate contact identifiers already exists in this store.",
        ) from exc

    db.refresh(customer)
    return customer


@router.get("", response_model=CustomerListResponse)
def list_customers(
    store_id: uuid.UUID = Query(..., description="Store UUID scoping this query."),
    search: str | None = Query(
        default=None,
        min_length=1,
        max_length=320,
        description="Case-insensitive search across name, phone, or email.",
    ),
    name: str | None = Query(
        default=None,
        min_length=1,
        max_length=255,
        description="Case-insensitive substring match against customer name.",
    ),
    phone: str | None = Query(
        default=None,
        min_length=1,
        max_length=32,
        description="Substring match against customer phone.",
    ),
    email: str | None = Query(
        default=None,
        min_length=1,
        max_length=320,
        description="Case-insensitive substring match against customer email.",
    ),
    page: int = Query(default=1, ge=1, description="1-based page number."),
    page_size: int = Query(default=20, ge=1, le=100, description="Items per page."),
    db: Session = Depends(get_db),
) -> CustomerListResponse:
    """List paginated customers belonging to a store with search filters."""
    get_store_or_404(db, store_id)

    filters = [Customer.store_id == store_id]
    if search is not None and search.strip():
        escaped = escape_like(search.strip())
        pattern = f"%{escaped}%"
        filters.append(
            or_(
                Customer.name.ilike(pattern, escape="\\"),
                Customer.phone.ilike(pattern, escape="\\"),
                Customer.email.ilike(pattern, escape="\\"),
            )
        )
    if name is not None and name.strip():
        escaped_name = escape_like(name.strip())
        filters.append(Customer.name.ilike(f"%{escaped_name}%", escape="\\"))
    if phone is not None and phone.strip():
        escaped_phone = escape_like(phone.strip())
        filters.append(Customer.phone.ilike(f"%{escaped_phone}%", escape="\\"))
    if email is not None and email.strip():
        escaped_email = escape_like(email.strip())
        filters.append(Customer.email.ilike(f"%{escaped_email}%", escape="\\"))

    total = db.scalar(select(func.count()).select_from(Customer).where(*filters)) or 0
    total_pages = math.ceil(total / page_size) if total > 0 else 0

    stmt = (
        select(Customer)
        .where(*filters)
        .order_by(Customer.created_at.desc(), Customer.id.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items = list(db.scalars(stmt).all())

    return CustomerListResponse(
        items=[CustomerResponse.model_validate(item) for item in items],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get("/{customer_id}", response_model=CustomerResponse)
def get_customer(
    customer_id: uuid.UUID,
    store_id: uuid.UUID = Query(..., description="Store UUID scoping this query."),
    db: Session = Depends(get_db),
) -> Customer:
    """Retrieve a single customer belonging to the specified store."""
    return _get_store_customer_or_404(db, store_id, customer_id)


@router.patch("/{customer_id}", response_model=CustomerResponse)
def update_customer(
    customer_id: uuid.UUID,
    payload: CustomerUpdate,
    store_id: uuid.UUID = Query(..., description="Store UUID scoping this update."),
    db: Session = Depends(get_db),
) -> Customer:
    """Partially update an existing customer within the specified store."""
    customer = _get_store_customer_or_404(db, store_id, customer_id)

    check_phone = (
        payload.phone
        if "phone" in payload.model_fields_set and payload.phone != customer.phone
        else None
    )
    check_email = (
        payload.email
        if "email" in payload.model_fields_set
        and (
            payload.email is None
            or customer.email is None
            or payload.email.lower() != customer.email.lower()
        )
        else None
    )
    check_whatsapp = (
        payload.whatsapp_id
        if "whatsapp_id" in payload.model_fields_set
        and payload.whatsapp_id != customer.whatsapp_id
        else None
    )
    check_instagram = (
        payload.instagram_id
        if "instagram_id" in payload.model_fields_set
        and payload.instagram_id != customer.instagram_id
        else None
    )

    _ensure_unique_customer_identifiers(
        db,
        store_id=store_id,
        phone=check_phone,
        email=check_email,
        whatsapp_id=check_whatsapp,
        instagram_id=check_instagram,
        exclude_customer_id=customer.id,
    )

    for field_name in payload.model_fields_set:
        setattr(customer, field_name, getattr(payload, field_name))

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A customer with duplicate contact identifiers already exists in this store.",
        ) from exc

    db.refresh(customer)
    return customer


@router.delete("/{customer_id}", status_code=status.HTTP_409_CONFLICT)
def delete_customer(
    customer_id: uuid.UUID,
    store_id: uuid.UUID = Query(..., description="Store UUID scoping this request."),
    db: Session = Depends(get_db),
) -> None:
    """Block physical deletion because customers lacks an active/soft-delete column."""
    _get_store_customer_or_404(db, store_id, customer_id)
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=(
            "Physical deletion of customers is disabled to preserve historical order "
            "and conversation relationships. Add an is_active or deleted_at column "
            "via an approved migration to enable soft deactivation."
        ),
    )
