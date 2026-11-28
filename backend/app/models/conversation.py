"""Conversation ORM model."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.ai_action_log import AIActionLog
    from app.models.channel import Channel
    from app.models.customer import Customer
    from app.models.message import Message
    from app.models.order import Order
    from app.models.store import Store


class Conversation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Store-scoped omnichannel customer conversation thread (WhatsApp / Instagram)."""

    __tablename__ = "conversations"
    __table_args__ = (
        UniqueConstraint("store_id", "id", name="uq_conversations_store_id_id"),
        ForeignKeyConstraint(
            ["store_id", "channel_id"],
            ["channels.store_id", "channels.id"],
            ondelete="RESTRICT",
            name="fk_conversations_store_channel_channels",
        ),
        ForeignKeyConstraint(
            ["store_id", "customer_id"],
            ["customers.store_id", "customers.id"],
            ondelete="RESTRICT",
            name="fk_conversations_store_customer_customers",
        ),
        Index(
            "uq_conversations_store_channel_external_thread",
            "store_id",
            "channel_id",
            "external_thread_id",
            unique=True,
            postgresql_where=text("external_thread_id IS NOT NULL"),
        ),
        Index(
            "ix_conversations_store_id_status_last_message_at",
            "store_id",
            "status",
            "last_message_at",
        ),
        CheckConstraint(
            "platform IN ('whatsapp', 'instagram')",
            name="conversation_platform_valid",
        ),
        CheckConstraint(
            "status IN ('open', 'pending_human', 'resolved', 'closed')",
            name="conversation_status_valid",
        ),
    )

    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stores.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    channel_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
        index=True,
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
        index=True,
    )
    platform: Mapped[str] = mapped_column(String(32), nullable=False)
    external_thread_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="open",
        server_default=text("'open'"),
    )
    last_message_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        index=True,
    )

    store: Mapped[Store] = relationship(
        back_populates="conversations",
        overlaps="channel,conversations,customer",
    )
    channel: Mapped[Channel] = relationship(
        back_populates="conversations",
        overlaps="store,conversations,customer",
    )
    customer: Mapped[Customer] = relationship(
        back_populates="conversations",
        overlaps="store,conversations,channel",
    )
    messages: Mapped[list[Message]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
        overlaps="store,messages",
    )
    orders: Mapped[list[Order]] = relationship(
        back_populates="conversation",
        overlaps="store,orders,customer,channel",
    )
    ai_action_logs: Mapped[list[AIActionLog]] = relationship(
        back_populates="conversation",
        overlaps="store,ai_action_logs,order",
    )
