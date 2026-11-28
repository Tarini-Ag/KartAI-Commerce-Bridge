"""Pydantic schemas for Customer Management API."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_PHONE_PATTERN = re.compile(r"^\+?[0-9]{7,15}$")
_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def clean_required_text(value: str, field_label: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_label} cannot be blank.")
    return cleaned


def _clean_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def normalize_customer_phone(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    if not stripped:
        return None
    compact = re.sub(r"[\s().-]+", "", stripped)
    if not _PHONE_PATTERN.fullmatch(compact):
        raise ValueError(
            "Phone number must contain 7 to 15 digits with an optional leading '+'."
        )
    return compact


def normalize_customer_email(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip().lower()
    if not cleaned:
        return None
    if len(cleaned) > 320 or not _EMAIL_PATTERN.fullmatch(cleaned):
        raise ValueError("Invalid email address format.")
    return cleaned


_normalize_phone = normalize_customer_phone
_normalize_email = normalize_customer_email


class CustomerCreate(BaseModel):
    """Request schema to create a store-scoped customer."""

    store_id: uuid.UUID
    name: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=320)
    whatsapp_id: str | None = Field(default=None, max_length=128)
    instagram_id: str | None = Field(default=None, max_length=128)
    metadata_json: dict[str, Any] = Field(default_factory=dict)

    @field_validator("name", "whatsapp_id", "instagram_id")
    @classmethod
    def validate_optional_text(cls, value: str | None) -> str | None:
        return _clean_optional_text(value)

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str | None) -> str | None:
        return _normalize_phone(value)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str | None) -> str | None:
        return _normalize_email(value)

    @model_validator(mode="after")
    def validate_has_identifier_or_name(self) -> CustomerCreate:
        if not any(
            (
                self.name,
                self.phone,
                self.email,
                self.whatsapp_id,
                self.instagram_id,
            )
        ):
            raise ValueError(
                "At least one of name, phone, email, whatsapp_id, or instagram_id must be provided."
            )
        return self


class CustomerUpdate(BaseModel):
    """Request schema to partially update an existing store customer."""

    name: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=320)
    whatsapp_id: str | None = Field(default=None, max_length=128)
    instagram_id: str | None = Field(default=None, max_length=128)
    metadata_json: dict[str, Any] | None = None

    @field_validator("name", "whatsapp_id", "instagram_id")
    @classmethod
    def validate_optional_text(cls, value: str | None) -> str | None:
        return _clean_optional_text(value)

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str | None) -> str | None:
        return _normalize_phone(value)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str | None) -> str | None:
        return _normalize_email(value)

    @model_validator(mode="after")
    def validate_update_payload(self) -> CustomerUpdate:
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided for update.")
        if "metadata_json" in self.model_fields_set and self.metadata_json is None:
            raise ValueError("metadata_json cannot be null.")
        return self


class CustomerResponse(BaseModel):
    """Serialized customer response aligned with the Customer ORM model."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    store_id: uuid.UUID
    name: str | None
    phone: str | None
    email: str | None
    whatsapp_id: str | None
    instagram_id: str | None
    metadata_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class CustomerListResponse(BaseModel):
    """Paginated list of store customers."""

    items: list[CustomerResponse]
    total: int
    page: int
    page_size: int
    total_pages: int
