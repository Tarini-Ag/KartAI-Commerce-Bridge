"""Google Gemini Interactions API provider adapter for the KartAI assistant."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from copy import deepcopy
from typing import Any

import httpx
from google import genai
from google.genai import errors as genai_errors

from app.assistant.config import GeminiSettings, get_gemini_settings
from app.assistant.permissions import (
    AssistantConfigurationError,
    AssistantProviderError,
    AssistantProviderRateLimitError,
    AssistantProviderTimeoutError,
)
from app.assistant.providers.base import ProviderToolCall, ProviderTurnResult
from app.assistant.registry import ToolDefinition, list_tools_for_role
from app.assistant.schemas import AssistantRole


def build_gemini_function_tool(tool: ToolDefinition) -> dict[str, Any]:
    """Convert a Step 6A ToolDefinition into a Gemini Interactions function tool declaration."""
    parameters = deepcopy(tool.input_schema.model_json_schema())
    return {
        "type": "function",
        "name": tool.name,
        "description": tool.description,
        "parameters": parameters,
    }


def build_gemini_tools_for_role(role: AssistantRole) -> list[dict[str, Any]]:
    """Convert all Step 6A tools permitted for a role into Gemini function declarations."""
    return [build_gemini_function_tool(tool) for tool in list_tools_for_role(role)]


def _to_gemini_input_steps(input_items: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Translate orchestration input_items into Gemini Interactions API stateless steps."""
    steps: list[dict[str, Any]] = []
    call_names_by_id: dict[str, str] = {}

    for item in input_items:
        item_type = item.get("type")
        if item_type == "provider_steps":
            raw_steps = item.get("steps") or []
            for step in raw_steps:
                if isinstance(step, dict):
                    steps.append(step)
                    if step.get("type") == "function_call":
                        step_id = step.get("id")
                        step_name = step.get("name")
                        if isinstance(step_id, str) and isinstance(step_name, str):
                            call_names_by_id[step_id] = step_name
            continue

        if item_type == "function_call":
            call_id = str(item.get("call_id", ""))
            name = str(item.get("name", ""))
            raw_args = item.get("arguments", "{}")
            try:
                parsed_args = (
                    json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                )
            except json.JSONDecodeError:
                parsed_args = {}
            if not isinstance(parsed_args, dict):
                parsed_args = {}
            if call_id and name:
                call_names_by_id[call_id] = name
            steps.append(
                {
                    "type": "function_call",
                    "id": call_id,
                    "name": name,
                    "arguments": parsed_args,
                }
            )
            continue

        if item_type == "function_call_output":
            call_id = str(item.get("call_id", ""))
            output_text = str(item.get("output", "{}"))
            is_error = False
            try:
                decoded = json.loads(output_text)
                if isinstance(decoded, dict) and decoded.get("ok") is False:
                    is_error = True
            except json.JSONDecodeError:
                pass
            result_step: dict[str, Any] = {
                "type": "function_result",
                "call_id": call_id,
                "result": [{"type": "text", "text": output_text}],
            }
            if call_id in call_names_by_id:
                result_step["name"] = call_names_by_id[call_id]
            if is_error:
                result_step["is_error"] = True
            steps.append(result_step)
            continue

        role = item.get("role")
        content = str(item.get("content", ""))
        if role == "assistant":
            steps.append(
                {
                    "type": "model_output",
                    "content": [{"type": "text", "text": content}],
                }
            )
        else:
            steps.append(
                {
                    "type": "user_input",
                    "content": [{"type": "text", "text": content}],
                }
            )

    return steps


def _extract_output_text(interaction: Any) -> str | None:
    text_attr = getattr(interaction, "output_text", None)
    if isinstance(text_attr, str) and text_attr.strip():
        return text_attr.strip()

    chunks: list[str] = []
    for step in getattr(interaction, "steps", []) or []:
        if getattr(step, "type", None) == "model_output":
            for block in getattr(step, "content", []) or []:
                if getattr(block, "type", None) == "text":
                    part_text = getattr(block, "text", None)
                    if isinstance(part_text, str) and part_text:
                        chunks.append(part_text)
    joined = "".join(chunks).strip()
    return joined or None


def _extract_tool_calls_and_steps(
    interaction: Any,
) -> tuple[list[ProviderToolCall], list[dict[str, Any]]]:
    calls: list[ProviderToolCall] = []
    dumped_steps: list[dict[str, Any]] = []

    for step in getattr(interaction, "steps", []) or []:
        if hasattr(step, "model_dump"):
            dumped_steps.append(step.model_dump(exclude_none=True))
        elif isinstance(step, dict):
            dumped_steps.append(dict(step))

        if getattr(step, "type", None) != "function_call":
            continue

        call_id = getattr(step, "id", None)
        name = getattr(step, "name", None)
        arguments = getattr(step, "arguments", None)

        if not isinstance(call_id, str) or not call_id.strip():
            raise AssistantProviderError("Gemini emitted a function call missing id.")
        if not isinstance(name, str) or not name.strip():
            raise AssistantProviderError("Gemini emitted a function call missing tool name.")

        if isinstance(arguments, dict):
            arguments_json = json.dumps(arguments)
        elif isinstance(arguments, str):
            arguments_json = arguments
        else:
            raise AssistantProviderError(
                f"Gemini emitted malformed arguments for tool '{name}'."
            )

        calls.append(
            ProviderToolCall(
                call_id=call_id,
                name=name,
                arguments_json=arguments_json,
            )
        )

    return calls, dumped_steps


class GeminiInteractionsProvider:
    """Async Google Gemini Interactions API adapter isolated behind AssistantProvider."""

    def __init__(
        self,
        *,
        settings: GeminiSettings | None = None,
        client: genai.Client | None = None,
    ) -> None:
        self._settings = settings or get_gemini_settings()
        self._client = client or genai.Client(
            api_key=self._settings.api_key.get_secret_value(),
            http_options={"timeout": self._settings.timeout_seconds},
        )

    @property
    def provider_name(self) -> str:
        return "gemini"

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
        """Send an Interactions API turn to Gemini and normalize text or function calls."""
        gemini_tools = [build_gemini_function_tool(tool) for tool in tools]
        gemini_input = _to_gemini_input_steps(input_items)

        try:
            interaction = await self._client.aio.interactions.create(
                model=self._settings.model,
                system_instruction=instructions,
                input=gemini_input,
                tools=gemini_tools,
                store=False,
                timeout=self._settings.timeout_seconds,
            )
        except (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException) as exc:
            raise AssistantProviderTimeoutError(
                "The AI assistant timed out while waiting for Gemini."
            ) from exc
        except httpx.RequestError as exc:
            raise AssistantProviderError(
                "Unable to reach Gemini service."
            ) from exc
        except genai_errors.APIError as exc:
            code = getattr(exc, "code", None)
            if code in (401, 403):
                raise AssistantConfigurationError(
                    "Gemini authentication failed. Verify GEMINI_API_KEY configuration."
                ) from exc
            if code == 429:
                raise AssistantProviderRateLimitError(
                    "The AI assistant is temporarily rate-limited. Please try again shortly."
                ) from exc
            if code in (408, 504):
                raise AssistantProviderTimeoutError(
                    "The AI assistant timed out while waiting for Gemini."
                ) from exc
            raise AssistantProviderError(
                "Gemini provider failed to generate a response."
            ) from exc
        except Exception as exc:  # noqa: BLE001
            raise AssistantProviderError(
                "Gemini provider failed unexpectedly while generating a response."
            ) from exc

        if getattr(interaction, "status", None) == "failed":
            raise AssistantProviderError(
                "Gemini interaction failed to complete."
            )

        tool_calls, dumped_steps = _extract_tool_calls_and_steps(interaction)
        output_text = _extract_output_text(interaction)

        return ProviderTurnResult(
            response_id=getattr(interaction, "id", None),
            output_text=output_text,
            tool_calls=tool_calls,
            raw_status=getattr(interaction, "status", None),
            provider_steps=dumped_steps,
        )
