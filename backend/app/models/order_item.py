"""OrderItem ORM model."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    Numeric,
    String,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.order import Order
    from app.models.product import Product
    from app.models.store import Store


class OrderItem(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Line item belonging to an order with purchase-time product snapshot fields."""

    __tablename__ = "order_items"
    __table_args__ = (
        ForeignKeyConstraint(
            ["store_id", "order_id"],
            ["orders.store_id", "orders.id"],
            ondelete="CASCADE",
            name="fk_order_items_store_order_orders",
        ),
        ForeignKeyConstraint(
            ["store_id", "product_id"],
            ["products.store_id", "products.id"],
            ondelete="RESTRICT",
            name="fk_order_items_store_product_products",
        ),
        CheckConstraint("unit_price >= 0", name="order_item_unit_price_non_negative"),
        CheckConstraint("quantity > 0", name="order_item_quantity_positive"),
        CheckConstraint("line_total >= 0", name="order_item_line_total_non_negative"),
    )

    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stores.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
        index=True,
    )
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        index=True,
    )
    product_name: Mapped[str] = mapped_column(String(255), nullable=False)
    sku: Mapped[str] = mapped_column(String(100), nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    line_total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)

    store: Mapped[Store] = relationship(
        back_populates="order_items",
        overlaps="items,order,product",
    )
    order: Mapped[Order] = relationship(
        back_populates="items",
        overlaps="store,order_items,product",
    )
    product: Mapped[Product | None] = relationship(
        back_populates="order_items",
        overlaps="items,order,order_items,store",
    )
