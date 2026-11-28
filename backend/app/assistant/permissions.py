"""Role-based permission checks and domain exceptions for AI Assistant tools."""

from __future__ import annotations

from app.assistant.schemas import AssistantContext, AssistantRole


class AssistantError(Exception):
    """Base exception for assistant tool execution failures."""


class AssistantPermissionError(AssistantError):
    """Raised when a role or context is not authorized to invoke a tool."""


class AssistantValidationError(AssistantError):
    """Raised when tool arguments or store configuration are invalid."""


class AssistantNotFoundError(AssistantError):
    """Raised when a store, product, or eligible order cannot be found."""


class AssistantConfigurationError(AssistantError):
    """Raised when required assistant provider configuration is missing or invalid."""


class AssistantProviderError(AssistantError):
    """Raised when an external LLM provider returns an error or malformed response."""


class AssistantProviderTimeoutError(AssistantProviderError):
    """Raised when an external LLM provider request times out."""


class AssistantProviderRateLimitError(AssistantProviderError):
    """Raised when an external LLM provider enforces a rate limit."""


class AssistantMaxIterationsError(AssistantError):
    """Raised when assistant tool execution exceeds the configured iteration limit."""


ROLE_PERMISSIONS: dict[AssistantRole, frozenset[str]] = {
    "buyer": frozenset(
        {
            "search_products",
            "check_stock_availability",
            "track_order",
        }
    ),
    "seller": frozenset(
        {
            "get_todays_orders",
            "get_sales_summary",
            "get_low_stock_products",
        }
    ),
}


def get_allowed_tools_for_role(role: AssistantRole) -> list[str]:
    """Return sorted tool names permitted for the given assistant role."""
    if role not in ROLE_PERMISSIONS:
        raise AssistantPermissionError(f"Unsupported assistant role: '{role}'.")
    return sorted(ROLE_PERMISSIONS[role])


def authorize_tool_call(
    context: AssistantContext,
    tool_name: str,
    *,
    require_customer: bool = False,
) -> None:
    """Validate role, store context, and optional customer identity before tool execution."""
    if context.role not in ROLE_PERMISSIONS:
        raise AssistantPermissionError(f"Unsupported assistant role: '{context.role}'.")

    allowed_tools = ROLE_PERMISSIONS[context.role]
    if tool_name not in allowed_tools:
        raise AssistantPermissionError(
            f"Role '{context.role}' is not permitted to invoke tool '{tool_name}'."
        )

    if require_customer and context.customer_id is None:
        raise AssistantPermissionError(
            f"Tool '{tool_name}' requires a customer_id in AssistantContext."
        )
