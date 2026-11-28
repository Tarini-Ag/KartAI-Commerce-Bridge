"""Inventory ORM model."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.product import Product
    from app.models.store import Store


class Inventory(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Store-scoped stock levels for a product."""

    __tablename__ = "inventory"
    __table_args__ = (
        UniqueConstraint("product_id", name="uq_inventory_product_id"),
        UniqueConstraint("store_id", "product_id", name="uq_inventory_store_id_product_id"),
        ForeignKeyConstraint(
            ["store_id", "product_id"],
            ["products.store_id", "products.id"],
            ondelete="CASCADE",
            name="fk_inventory_store_product_products",
        ),
        CheckConstraint(
            "available_quantity >= 0",
            name="inventory_available_quantity_non_negative",
        ),
        CheckConstraint(
            "low_stock_threshold >= 0",
            name="inventory_low_stock_threshold_non_negative",
        ),
    )

    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stores.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
        index=True,
    )
    available_quantity: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    low_stock_threshold: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=5,
        server_default=text("5"),
    )

    store: Mapped[Store] = relationship(
        back_populates="inventory_items",
        overlaps="inventory,product",
    )
    product: Mapped[Product] = relationship(
        back_populates="inventory",
        overlaps="store,inventory_items",
    )
