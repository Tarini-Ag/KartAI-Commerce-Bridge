"""Pydantic schemas for the Seller AI Assistant HTTP API."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.customer import clean_required_text

MAX_REQUEST_HISTORY_ITEMS = 100


class SellerAssistantHistoryMessage(BaseModel):
    """Single bounded prior conversation message in a seller chat request."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=4000)

    @field_validator("content")
    @classmethod
    def validate_content(cls, value: str) -> str:
        return clean_required_text(value, "Message content")


class SellerAssistantChatRequest(BaseModel):
    """Seller chat request scoped strictly to the configured demo store."""

    model_config = ConfigDict(extra="forbid")

    store_id: uuid.UUID
    message: str = Field(..., min_length=1, max_length=4000)
    history: list[SellerAssistantHistoryMessage] = Field(
        default_factory=list,
        max_length=MAX_REQUEST_HISTORY_ITEMS,
    )

    @field_validator("message")
    @classmethod
    def validate_message(cls, value: str) -> str:
        return clean_required_text(value, "Message")


class SellerAssistantToolTrace(BaseModel):
    """Safe audit summary of a tool call attempted during an assistant turn."""

    call_id: str
    tool_name: str
    status: Literal["executed", "rejected"]
    error_type: str | None = None


class SellerAssistantChatResponse(BaseModel):
    """Structured response returned by POST /api/v1/assistant/seller/chat."""

    role: Literal["buyer", "seller"]
    store_id: uuid.UUID
    provider: str
    model: str
    assistant_mode: Literal["llm", "tool_fallback"] = "llm"
    fallback_reason: str | None = None
    message: str
    iterations: int
    tool_calls: list[SellerAssistantToolTrace] = Field(default_factory=list)
