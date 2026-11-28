"""LLM provider adapters and factory for the KartAI assistant."""

from app.assistant.config import AssistantProviderName, get_selected_provider_name
from app.assistant.permissions import AssistantConfigurationError
from app.assistant.providers.base import (
    AssistantProvider,
    ProviderToolCall,
    ProviderTurnResult,
)
from app.assistant.providers.gemini_provider import (
    GeminiInteractionsProvider,
    build_gemini_function_tool,
    build_gemini_tools_for_role,
)
from app.assistant.providers.openai_provider import (
    OpenAIResponsesProvider,
    build_openai_function_tool,
    build_openai_tools_for_role,
)


def create_assistant_provider(
    provider_name: AssistantProviderName | None = None,
) -> AssistantProvider:
    """Instantiate the configured LLM provider adapter."""
    selected = provider_name or get_selected_provider_name()
    if selected == "openai":
        return OpenAIResponsesProvider()
    if selected == "gemini":
        return GeminiInteractionsProvider()
    raise AssistantConfigurationError(f"Unsupported assistant provider: '{selected}'.")


__all__ = [
    "AssistantProvider",
    "GeminiInteractionsProvider",
    "OpenAIResponsesProvider",
    "ProviderToolCall",
    "ProviderTurnResult",
    "build_gemini_function_tool",
    "build_gemini_tools_for_role",
    "build_openai_function_tool",
    "build_openai_tools_for_role",
    "create_assistant_provider",
]
