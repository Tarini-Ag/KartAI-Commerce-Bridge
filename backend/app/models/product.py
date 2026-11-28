"""Product ORM model."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.inventory import Inventory
    from app.models.order_item import OrderItem
    from app.models.store import Store


class Product(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Store-scoped catalog product."""

    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("store_id", "sku", name="uq_products_store_id_sku"),
        UniqueConstraint("store_id", "id", name="uq_products_store_id_id"),
        Index("ix_products_store_id_is_active", "store_id", "is_active"),
        Index("ix_products_store_id_category", "store_id", "category"),
        CheckConstraint("price >= 0", name="product_price_non_negative"),
        CheckConstraint("char_length(currency) = 3", name="product_currency_iso3"),
    )

    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stores.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    sku: Mapped[str] = mapped_column(String(100), nullable=False)
    category: Mapped[str | None] = mapped_column(String(120), nullable=True)
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default="INR",
        server_default=text("'INR'"),
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )

    store: Mapped[Store] = relationship(back_populates="products")
    inventory: Mapped[Inventory | None] = relationship(
        back_populates="product",
        uselist=False,
        cascade="all, delete-orphan",
        overlaps="store,inventory_items",
    )
    order_items: Mapped[list[OrderItem]] = relationship(
        back_populates="product",
        overlaps="items,order,order_items,store",
    )
