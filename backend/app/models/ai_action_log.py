"""AIActionLog ORM model."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.conversation import Conversation
    from app.models.order import Order
    from app.models.store import Store


class AIActionLog(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Audit log of AI actions executed within a store without storing secrets."""

    __tablename__ = "ai_action_logs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["store_id", "conversation_id"],
            ["conversations.store_id", "conversations.id"],
            ondelete="RESTRICT",
            name="fk_ai_action_logs_store_conversation_conversations",
        ),
        ForeignKeyConstraint(
            ["store_id", "order_id"],
            ["orders.store_id", "orders.id"],
            ondelete="RESTRICT",
            name="fk_ai_action_logs_store_order_orders",
        ),
        Index(
            "ix_ai_action_logs_store_id_execution_status_created_at",
            "store_id",
            "execution_status",
            "created_at",
        ),
        CheckConstraint(
            "execution_status IN ('pending', 'running', 'succeeded', 'failed', 'skipped')",
            name="ai_action_log_execution_status_valid",
        ),
        CheckConstraint(
            "latency_ms IS NULL OR latency_ms >= 0",
            name="ai_action_log_latency_non_negative",
        ),
    )

    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stores.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        index=True,
    )
    order_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        index=True,
    )
    action_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    input_summary: Mapped[str] = mapped_column(Text, nullable=False)
    execution_status: Mapped[str] = mapped_column(String(32), nullable=False)
    result_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    store: Mapped[Store] = relationship(
        back_populates="ai_action_logs",
        overlaps="conversation,order",
    )
    conversation: Mapped[Conversation | None] = relationship(
        back_populates="ai_action_logs",
        overlaps="store,ai_action_logs,order",
    )
    order: Mapped[Order | None] = relationship(
        back_populates="ai_action_logs",
        overlaps="store,ai_action_logs,conversation",
    )
