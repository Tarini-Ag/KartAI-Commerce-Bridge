"""Message ORM model."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.conversation import Conversation
    from app.models.store import Store


class Message(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Store-scoped message exchanged within a WhatsApp or Instagram conversation."""

    __tablename__ = "messages"
    __table_args__ = (
        ForeignKeyConstraint(
            ["store_id", "conversation_id"],
            ["conversations.store_id", "conversations.id"],
            ondelete="CASCADE",
            name="fk_messages_store_conversation_conversations",
        ),
        Index(
            "uq_messages_store_platform_external_message_id",
            "store_id",
            "platform",
            "external_message_id",
            unique=True,
            postgresql_where=text("external_message_id IS NOT NULL"),
        ),
        Index(
            "ix_messages_conversation_id_sent_at",
            "conversation_id",
            "sent_at",
        ),
        CheckConstraint(
            "platform IN ('whatsapp', 'instagram')",
            name="message_platform_valid",
        ),
        CheckConstraint(
            "direction IN ('inbound', 'outbound')",
            name="message_direction_valid",
        ),
        CheckConstraint(
            "sender_type IN ('customer', 'ai', 'agent', 'system')",
            name="message_sender_type_valid",
        ),
    )

    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stores.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
        index=True,
    )
    platform: Mapped[str] = mapped_column(String(32), nullable=False)
    direction: Mapped[str] = mapped_column(String(16), nullable=False)
    sender_type: Mapped[str] = mapped_column(String(16), nullable=False)
    message_type: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="text",
        server_default=text("'text'"),
    )
    external_message_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    sent_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    store: Mapped[Store] = relationship(
        back_populates="messages",
        overlaps="conversation",
    )
    conversation: Mapped[Conversation] = relationship(
        back_populates="messages",
        overlaps="store,messages",
    )
