"""Customer ORM model."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import ForeignKey, Index, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.conversation import Conversation
    from app.models.order import Order
    from app.models.store import Store


class Customer(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Store-scoped customer record."""

    __tablename__ = "customers"
    __table_args__ = (
        UniqueConstraint("store_id", "id", name="uq_customers_store_id_id"),
        Index(
            "uq_customers_store_id_phone_not_null",
            "store_id",
            "phone",
            unique=True,
            postgresql_where=text("phone IS NOT NULL"),
        ),
        Index(
            "uq_customers_store_id_whatsapp_id_not_null",
            "store_id",
            "whatsapp_id",
            unique=True,
            postgresql_where=text("whatsapp_id IS NOT NULL"),
        ),
        Index(
            "uq_customers_store_id_instagram_id_not_null",
            "store_id",
            "instagram_id",
            unique=True,
            postgresql_where=text("instagram_id IS NOT NULL"),
        ),
    )

    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stores.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    whatsapp_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    instagram_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )

    store: Mapped[Store] = relationship(back_populates="customers")
    conversations: Mapped[list[Conversation]] = relationship(
        back_populates="customer",
        overlaps="store,conversations",
    )
    orders: Mapped[list[Order]] = relationship(
        back_populates="customer",
        overlaps="store,orders",
    )
