"""Channel ORM model."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.conversation import Conversation
    from app.models.order import Order
    from app.models.store import Store


class Channel(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """External messaging channel connected to a store without storing plaintext secrets."""

    __tablename__ = "channels"
    __table_args__ = (
        UniqueConstraint(
            "provider",
            "external_account_id",
            name="uq_channels_provider_external_account_id",
        ),
        UniqueConstraint("store_id", "id", name="uq_channels_store_id_id"),
        Index("ix_channels_store_id_provider", "store_id", "provider"),
        CheckConstraint(
            "provider IN ('whatsapp', 'instagram')",
            name="channel_provider_valid",
        ),
        CheckConstraint(
            "status IN ('pending', 'connected', 'disconnected', 'error')",
            name="channel_status_valid",
        ),
    )

    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stores.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    external_account_id: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    handle_or_phone: Mapped[str | None] = mapped_column(String(128), nullable=True)
    credential_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="pending",
        server_default=text("'pending'"),
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )

    store: Mapped[Store] = relationship(back_populates="channels")
    conversations: Mapped[list[Conversation]] = relationship(
        back_populates="channel",
        overlaps="store,conversations",
    )
    orders: Mapped[list[Order]] = relationship(
        back_populates="channel",
        overlaps="store,orders",
    )
