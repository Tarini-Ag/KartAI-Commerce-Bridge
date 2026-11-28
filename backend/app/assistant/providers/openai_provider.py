"""OpenAI Responses API provider adapter for the KartAI assistant."""

from __future__ import annotations

from collections.abc import Sequence
from copy import deepcopy
from typing import Any

from openai import (
    APIConnectionError,
    APIError,
    APITimeoutError,
    AsyncOpenAI,
    AuthenticationError,
    OpenAIError,
    RateLimitError,
)
from openai.types.responses import FunctionToolParam, Response

from app.assistant.config import OpenAISettings, get_openai_settings
from app.assistant.permissions import (
    AssistantConfigurationError,
    AssistantProviderError,
    AssistantProviderRateLimitError,
    AssistantProviderTimeoutError,
)
from app.assistant.providers.base import ProviderToolCall, ProviderTurnResult
from app.assistant.registry import ToolDefinition, list_tools_for_role
from app.assistant.schemas import AssistantRole


def _enforce_no_additional_properties(node: Any) -> Any:
    """Recursively ensure additionalProperties=False on JSON Schema object definitions."""
    if isinstance(node, dict):
        if node.get("type") == "object" or "properties" in node:
            node.setdefault("additionalProperties", False)
        for value in node.values():
            _enforce_no_additional_properties(value)
    elif isinstance(node, list):
        for item in node:
            _enforce_no_additional_properties(item)
    return node


def _is_strict_schema_compatible(parameters: dict[str, Any]) -> bool:
    """Return True only when all object properties are required without extra JSON bounds."""
    if "$defs" in parameters:
        return False
    properties = parameters.get("properties")
    if not isinstance(properties, dict):
        return False
    required = set(parameters.get("required") or [])
    if set(properties.keys()) != required:
        return False
    unsupported_strict_keys = {"minimum", "maximum", "minLength", "maxLength", "multipleOf"}
    for prop_schema in properties.values():
        if isinstance(prop_schema, dict) and unsupported_strict_keys.intersection(prop_schema):
            return False
    return True


def build_openai_function_tool(tool: ToolDefinition) -> FunctionToolParam:
    """Convert a Step 6A ToolDefinition into an OpenAI Responses API function tool schema."""
    parameters = _enforce_no_additional_properties(
        deepcopy(tool.input_schema.model_json_schema())
    )
    strict = _is_strict_schema_compatible(parameters)
    return {
        "type": "function",
        "name": tool.name,
        "description": tool.description,
        "parameters": parameters,
        "strict": strict,
    }


def build_openai_tools_for_role(role: AssistantRole) -> list[FunctionToolParam]:
    """Convert all Step 6A tools permitted for a role into OpenAI function schemas."""
    return [build_openai_function_tool(tool) for tool in list_tools_for_role(role)]


def _extract_output_text(response: Response) -> str | None:
    text_attr = getattr(response, "output_text", None)
    if isinstance(text_attr, str) and text_attr.strip():
        return text_attr.strip()

    chunks: list[str] = []
    for item in getattr(response, "output", []) or []:
        if getattr(item, "type", None) == "message":
            for block in getattr(item, "content", []) or []:
                if getattr(block, "type", None) in {"output_text", "text"}:
                    part_text = getattr(block, "text", None)
                    if isinstance(part_text, str) and part_text:
                        chunks.append(part_text)
    joined = "".join(chunks).strip()
    return joined or None


def _extract_tool_calls(response: Response) -> list[ProviderToolCall]:
    calls: list[ProviderToolCall] = []
    for item in getattr(response, "output", []) or []:
        if getattr(item, "type", None) != "function_call":
            continue
        call_id = getattr(item, "call_id", None)
        name = getattr(item, "name", None)
        arguments = getattr(item, "arguments", None)
        if not isinstance(call_id, str) or not call_id.strip():
            raise AssistantProviderError("Model emitted a function call missing call_id.")
        if not isinstance(name, str) or not name.strip():
            raise AssistantProviderError("Model emitted a function call missing tool name.")
        if not isinstance(arguments, str):
            raise AssistantProviderError(
                f"Model emitted malformed non-string arguments for tool '{name}'."
            )
        calls.append(
            ProviderToolCall(
                call_id=call_id,
                name=name,
                arguments_json=arguments,
            )
        )
    return calls


class OpenAIResponsesProvider:
    """Async OpenAI Responses API adapter isolated behind AssistantProvider."""

    def __init__(
        self,
        *,
        settings: OpenAISettings | None = None,
        client: AsyncOpenAI | None = None,
    ) -> None:
        self._settings = settings or get_openai_settings()
        self._client = client or AsyncOpenAI(
            api_key=self._settings.api_key.get_secret_value(),
            timeout=self._settings.timeout_seconds,
        )

    @property
    def provider_name(self) -> str:
        return "openai"

    @property
    def model_name(self) -> str:
        return self._settings.model

    async def generate_turn(
        self,
        *,
        instructions: str,
        input_items: Sequence[dict[str, Any]],
        tools: Sequence[ToolDefinition],
    ) -> ProviderTurnResult:
        """Send a Responses API turn to OpenAI and normalize text or function calls."""
        tool_schemas = [build_openai_function_tool(tool) for tool in tools]

        try:
            response = await self._client.responses.create(
                model=self._settings.model,
                instructions=instructions,
                input=list(input_items),  # type: ignore[arg-type]
                tools=tool_schemas,
                store=False,
            )
        except APITimeoutError as exc:
            raise AssistantProviderTimeoutError(
                "The AI assistant timed out while waiting for OpenAI."
            ) from exc
        except RateLimitError as exc:
            raise AssistantProviderRateLimitError(
                "The AI assistant is temporarily rate-limited. Please try again shortly."
            ) from exc
        except AuthenticationError as exc:
            raise AssistantConfigurationError(
                "OpenAI authentication failed. Verify OPENAI_API_KEY configuration."
            ) from exc
        except APIConnectionError as exc:
            raise AssistantProviderError(
                "Unable to reach OpenAI service."
            ) from exc
        except (APIError, OpenAIError) as exc:
            raise AssistantProviderError(
                "OpenAI provider failed to generate a response."
            ) from exc

        tool_calls = _extract_tool_calls(response)
        output_text = _extract_output_text(response)

        return ProviderTurnResult(
            response_id=getattr(response, "id", None),
            output_text=output_text,
            tool_calls=tool_calls,
            raw_status=getattr(response, "status", None),
        )
