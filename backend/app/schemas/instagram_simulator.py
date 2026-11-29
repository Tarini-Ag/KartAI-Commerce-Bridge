"""Pydantic schemas for the Instagram DM Simulator (Demo Mode) API."""

from __future__ import annotations

import re
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.customer import clean_required_text, normalize_customer_phone

_INSTAGRAM_HANDLE_PATTERN = re.compile(r"^[A-Za-z0-9._]{1,64}$")


def normalize_instagram_handle(value: str) -> str:
    """Normalize an Instagram handle by trimming whitespace, stripping leading '@', and lowercasing."""
    cleaned = value.strip().lstrip("@").strip()
    if not cleaned:
        raise ValueError("Instagram handle cannot be blank.")
    if not _INSTAGRAM_HANDLE_PATTERN.fullmatch(cleaned) or ".." in cleaned:
        raise ValueError(
            "Instagram handle may contain letters, numbers, periods, and underscores only (max 64 chars)."
        )
    return cleaned.lower()


class SimulatorInstagramStartConversationRequest(BaseModel):
    """Start or resume a simulated Instagram DM conversation for a buyer."""

    model_config = ConfigDict(extra="forbid")

    store_id: uuid.UUID
    instagram_handle: str = Field(..., min_length=1, max_length=66)
    name: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=32)

    @field_validator("instagram_handle")
    @classmethod
    def validate_instagram_handle(cls, value: str) -> str:
        return normalize_instagram_handle(value)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str | None) -> str | None:
        return normalize_customer_phone(value)


class SimulatorInstagramConfirmOrderRequest(BaseModel):
    """Idempotent order confirmation submitted from the Instagram DM simulator."""

    model_config = ConfigDict(extra="forbid")

    store_id: uuid.UUID
    checkout_token: uuid.UUID
    product_id: uuid.UUID
    quantity: int = Field(..., gt=0, le=100_000)
    delivery_address: str = Field(..., min_length=1, max_length=1000)
    phone: str | None = Field(default=None, max_length=32)

    @field_validator("delivery_address")
    @classmethod
    def validate_address(cls, value: str) -> str:
        return clean_required_text(value, "Delivery address")

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str | None) -> str | None:
        return normalize_customer_phone(value)
