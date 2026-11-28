"""Provider-agnostic AI Assistant tool registry and validated dispatcher."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from app.assistant.permissions import (
    AssistantNotFoundError,
    AssistantValidationError,
    authorize_tool_call,
)
from app.assistant.schemas import (
    AssistantContext,
    AssistantRole,
    CheckStockInput,
    CheckStockOutput,
    GetLowStockProductsInput,
    GetLowStockProductsOutput,
    GetSalesSummaryInput,
    GetSalesSummaryOutput,
    GetTodaysOrdersInput,
    GetTodaysOrdersOutput,
    SearchProductsInput,
    SearchProductsOutput,
    TrackOrderInput,
    TrackOrderOutput,
)
from app.assistant.tools import (
    check_stock_availability,
    get_low_stock_products,
    get_sales_summary,
    get_todays_orders,
    search_products,
    track_order,
)


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    """Metadata and execution binding for a single assistant business tool."""

    name: str
    description: str
    permitted_role: AssistantRole
    input_schema: type[BaseModel]
    output_schema: type[BaseModel]
    handler: Callable[[Session, AssistantContext, Any], BaseModel]

    def to_json_schema(self) -> dict[str, Any]:
        """Export provider-neutral tool specification for OpenAI/Gemini adapters."""
        return {
            "name": self.name,
            "description": self.description,
            "permitted_role": self.permitted_role,
            "parameters": self.input_schema.model_json_schema(),
        }


_TOOLS: tuple[ToolDefinition, ...] = (
    ToolDefinition(
        name="search_products",
        description=(
            "Search active catalog products in the current store by keyword, category, "
            "and optional minimum/maximum price."
        ),
        permitted_role="buyer",
        input_schema=SearchProductsInput,
        output_schema=SearchProductsOutput,
        handler=search_products,
    ),
    ToolDefinition(
        name="check_stock_availability",
        description="Check current read-only stock availability for a product in the store.",
        permitted_role="buyer",
        input_schema=CheckStockInput,
        output_schema=CheckStockOutput,
        handler=check_stock_availability,
    ),
    ToolDefinition(
        name="track_order",
        description=(
            "Track a customer's order status, placement time, line items, and total "
            "within the current store."
        ),
        permitted_role="buyer",
        input_schema=TrackOrderInput,
        output_schema=TrackOrderOutput,
        handler=track_order,
    ),
    ToolDefinition(
        name="get_todays_orders",
        description=(
            "Retrieve order count and summaries for the store's current local calendar day."
        ),
        permitted_role="seller",
        input_schema=GetTodaysOrdersInput,
        output_schema=GetTodaysOrdersOutput,
        handler=get_todays_orders,
    ),
    ToolDefinition(
        name="get_sales_summary",
        description=(
            "Compute realized sales totals and order status counts for the store "
            "excluding cancelled, refunded, and pending orders."
        ),
        permitted_role="seller",
        input_schema=GetSalesSummaryInput,
        output_schema=GetSalesSummaryOutput,
        handler=get_sales_summary,
    ),
    ToolDefinition(
        name="get_low_stock_products",
        description=(
            "List store products whose available stock quantity is at or below their "
            "low-stock threshold."
        ),
        permitted_role="seller",
        input_schema=GetLowStockProductsInput,
        output_schema=GetLowStockProductsOutput,
        handler=get_low_stock_products,
    ),
)

TOOL_REGISTRY: dict[str, ToolDefinition] = {tool.name: tool for tool in _TOOLS}


def get_tool_definition(tool_name: str) -> ToolDefinition:
    """Fetch a registered ToolDefinition or raise AssistantNotFoundError."""
    tool = TOOL_REGISTRY.get(tool_name)
    if tool is None:
        raise AssistantNotFoundError(f"Unknown assistant tool: '{tool_name}'.")
    return tool


def list_tools_for_role(role: AssistantRole) -> list[ToolDefinition]:
    """Return all registered tools permitted for the specified role."""
    return [tool for tool in _TOOLS if tool.permitted_role == role]


def execute_tool(
    db: Session,
    context: AssistantContext,
    tool_name: str,
    raw_arguments: dict[str, Any] | BaseModel | None = None,
) -> BaseModel:
    """Validate permissions and arguments, then execute a registered tool."""
    tool = get_tool_definition(tool_name)
    authorize_tool_call(context, tool.name)

    try:
        if raw_arguments is None:
            parsed_input = tool.input_schema()
        elif isinstance(raw_arguments, tool.input_schema):
            parsed_input = raw_arguments
        elif isinstance(raw_arguments, BaseModel):
            parsed_input = tool.input_schema.model_validate(raw_arguments.model_dump())
        else:
            parsed_input = tool.input_schema.model_validate(raw_arguments)
    except ValidationError as exc:
        raise AssistantValidationError(f"Invalid arguments for tool '{tool_name}': {exc}") from exc

    return tool.handler(db, context, parsed_input)
