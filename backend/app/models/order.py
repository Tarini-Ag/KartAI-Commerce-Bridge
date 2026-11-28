"""Order ORM model."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.ai_action_log import AIActionLog
    from app.models.channel import Channel
    from app.models.conversation import Conversation
    from app.models.customer import Customer
    from app.models.order_item import OrderItem
    from app.models.store import Store


class Order(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Store-scoped customer order attributed to a customer and optional channel."""

    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint("store_id", "order_number", name="uq_orders_store_id_order_number"),
        UniqueConstraint("store_id", "id", name="uq_orders_store_id_id"),
        ForeignKeyConstraint(
            ["store_id", "customer_id"],
            ["customers.store_id", "customers.id"],
            ondelete="RESTRICT",
            name="fk_orders_store_customer_customers",
        ),
        ForeignKeyConstraint(
            ["store_id", "channel_id"],
            ["channels.store_id", "channels.id"],
            ondelete="RESTRICT",
            name="fk_orders_store_channel_channels",
        ),
        ForeignKeyConstraint(
            ["store_id", "conversation_id"],
            ["conversations.store_id", "conversations.id"],
            ondelete="RESTRICT",
            name="fk_orders_store_conversation_conversations",
        ),
        Index("ix_orders_store_id_status_placed_at", "store_id", "status", "placed_at"),
        CheckConstraint("total_amount >= 0", name="order_total_amount_non_negative"),
        CheckConstraint("char_length(currency) = 3", name="order_currency_iso3"),
        CheckConstraint(
            "status IN ('pending', 'confirmed', 'paid', 'fulfilled', 'cancelled', 'refunded')",
            name="order_status_valid",
        ),
    )

    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stores.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
        index=True,
    )
    channel_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        index=True,
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        index=True,
    )
    order_number: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="pending",
        server_default=text("'pending'"),
    )
    total_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default="INR",
        server_default=text("'INR'"),
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    placed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    store: Mapped[Store] = relationship(
        back_populates="orders",
        overlaps="customer,channel,conversation",
    )
    customer: Mapped[Customer] = relationship(
        back_populates="orders",
        overlaps="store,orders,channel,conversation",
    )
    channel: Mapped[Channel | None] = relationship(
        back_populates="orders",
        overlaps="store,orders,customer,conversation",
    )
    conversation: Mapped[Conversation | None] = relationship(
        back_populates="orders",
        overlaps="store,orders,customer,channel",
    )
    items: Mapped[list[OrderItem]] = relationship(
        back_populates="order",
        cascade="all, delete-orphan",
        overlaps="store,order_items",
    )
    ai_action_logs: Mapped[list[AIActionLog]] = relationship(
        back_populates="order",
        overlaps="store,ai_action_logs,conversation",
    )
