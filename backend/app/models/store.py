"""Store ORM model."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.ai_action_log import AIActionLog
    from app.models.channel import Channel
    from app.models.conversation import Conversation
    from app.models.customer import Customer
    from app.models.inventory import Inventory
    from app.models.message import Message
    from app.models.order import Order
    from app.models.order_item import OrderItem
    from app.models.product import Product
    from app.models.seller import Seller


class Store(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Tenant store boundary owned by a seller."""

    __tablename__ = "stores"
    __table_args__ = (
        UniqueConstraint("seller_id", "slug", name="uq_stores_seller_id_slug"),
        CheckConstraint(
            "char_length(default_currency) = 3",
            name="store_currency_iso3",
        ),
    )

    seller_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sellers.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(120), nullable=False, unique=True, index=True)
    default_currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default="INR",
        server_default=text("'INR'"),
    )
    timezone: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="Asia/Kolkata",
        server_default=text("'Asia/Kolkata'"),
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )

    seller: Mapped[Seller] = relationship(back_populates="stores")
    channels: Mapped[list[Channel]] = relationship(
        back_populates="store",
        cascade="all, delete-orphan",
    )
    products: Mapped[list[Product]] = relationship(
        back_populates="store",
        cascade="all, delete-orphan",
    )
    inventory_items: Mapped[list[Inventory]] = relationship(
        back_populates="store",
        cascade="all, delete-orphan",
    )
    customers: Mapped[list[Customer]] = relationship(
        back_populates="store",
        cascade="all, delete-orphan",
    )
    conversations: Mapped[list[Conversation]] = relationship(
        back_populates="store",
        cascade="all, delete-orphan",
    )
    messages: Mapped[list[Message]] = relationship(
        back_populates="store",
        cascade="all, delete-orphan",
    )
    orders: Mapped[list[Order]] = relationship(
        back_populates="store",
        cascade="all, delete-orphan",
    )
    order_items: Mapped[list[OrderItem]] = relationship(
        back_populates="store",
        cascade="all, delete-orphan",
    )
    ai_action_logs: Mapped[list[AIActionLog]] = relationship(
        back_populates="store",
        cascade="all, delete-orphan",
    )
