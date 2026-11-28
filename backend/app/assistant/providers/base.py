"""Provider-agnostic interfaces and response models for AI Assistant LLM adapters."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.assistant.registry import ToolDefinition


@dataclass(frozen=True, slots=True)
class ProviderToolCall:
    """Normalized function call emitted by an LLM provider."""

    call_id: str
    name: str
    arguments_json: str


@dataclass(frozen=True, slots=True)
class ProviderTurnResult:
    """Normalized single-turn output from an LLM provider."""

    response_id: str | None
    output_text: str | None
    tool_calls: list[ProviderToolCall] = field(default_factory=list)
    raw_status: str | None = None
    provider_steps: list[dict[str, Any]] = field(default_factory=list)


class AssistantProvider(Protocol):
    """Protocol implemented by interchangeable LLM provider adapters (OpenAI, Gemini, etc.)."""

    @property
    def provider_name(self) -> str:
        """Identifier of the underlying LLM provider."""
        ...

    @property
    def model_name(self) -> str:
        """Configured model identifier."""
        ...

    async def generate_turn(
        self,
        *,
        instructions: str,
        input_items: Sequence[dict[str, Any]],
        tools: Sequence[ToolDefinition],
    ) -> ProviderTurnResult:
        """Execute a single model turn and return normalized text or tool calls."""
        ...
