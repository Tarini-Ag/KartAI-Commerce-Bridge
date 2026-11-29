"""Pydantic schemas for the WhatsApp Simulator (Demo Mode) API."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.customer import (
    clean_required_text,
    normalize_customer_phone,
)
from app.schemas.storefront import StorefrontCheckoutResponse


class SimulatorCustomerSummary(BaseModel):
    """Minimal buyer profile attached to a simulated channel thread."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str | None
    phone: str | None
    whatsapp_id: str | None
    instagram_id: str | None = None


class SimulatorMessageResponse(BaseModel):
    """Persisted WhatsApp simulator message."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    conversation_id: uuid.UUID
    direction: Literal["inbound", "outbound"]
    sender_type: Literal["customer", "ai", "agent", "system"]
    message_type: str
    body: str | None
    payload_json: dict[str, Any] = Field(default_factory=dict)
    sent_at: datetime


class SimulatorConversationSummary(BaseModel):
    """Conversation thread summary shown in the left WhatsApp list."""

    id: uuid.UUID
    store_id: uuid.UUID
    channel_id: uuid.UUID
    customer: SimulatorCustomerSummary
    status: str
    last_message_at: datetime | None
    last_message_preview: str | None = None
    created_at: datetime


class SimulatorConversationListResponse(BaseModel):
    """Collection of simulated WhatsApp conversations for the configured demo store."""

    store_id: uuid.UUID
    channel_id: uuid.UUID
    demo_mode: bool = True
    conversations: list[SimulatorConversationSummary] = Field(default_factory=list)


class SimulatorConversationDetailResponse(BaseModel):
    """Full simulated WhatsApp thread with persisted messages."""

    conversation: SimulatorConversationSummary
    messages: list[SimulatorMessageResponse] = Field(default_factory=list)


class SimulatorStartConversationRequest(BaseModel):
    """Start or resume a simulated WhatsApp conversation for a buyer."""

    model_config = ConfigDict(extra="forbid")

    store_id: uuid.UUID
    name: str = Field(..., min_length=1, max_length=255)
    phone: str = Field(..., min_length=1, max_length=32)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return clean_required_text(value, "Buyer name")

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        normalized = normalize_customer_phone(value)
        if normalized is None:
            raise ValueError("Phone number cannot be blank.")
        return normalized


class SimulatorSendMessageRequest(BaseModel):
    """Buyer inbound message inside an existing WhatsApp simulator conversation."""

    model_config = ConfigDict(extra="forbid")

    store_id: uuid.UUID
    message: str = Field(..., min_length=1, max_length=4000)

    @field_validator("message")
    @classmethod
    def validate_message(cls, value: str) -> str:
        return clean_required_text(value, "Message")


class SimulatorCheckStockRequest(BaseModel):
    """Buyer product & quantity selection inside a simulated conversation."""

    model_config = ConfigDict(extra="forbid")

    store_id: uuid.UUID
    product_id: uuid.UUID
    quantity: int = Field(default=1, gt=0, le=100_000)


class SimulatorConfirmOrderRequest(BaseModel):
    """Idempotent order confirmation submitted from the WhatsApp simulator."""

    model_config = ConfigDict(extra="forbid")

    store_id: uuid.UUID
    checkout_token: uuid.UUID
    product_id: uuid.UUID
    quantity: int = Field(..., gt=0, le=100_000)
    delivery_address: str = Field(..., min_length=1, max_length=1000)

    @field_validator("delivery_address")
    @classmethod
    def validate_address(cls, value: str) -> str:
        return clean_required_text(value, "Delivery address")


class SimulatorMessageExchangeResponse(BaseModel):
    """Newly persisted inbound + outbound messages returned after a simulator action."""

    conversation: SimulatorConversationSummary
    appended_messages: list[SimulatorMessageResponse] = Field(default_factory=list)
    order: StorefrontCheckoutResponse | None = None
    created_new_order: bool | None = None
