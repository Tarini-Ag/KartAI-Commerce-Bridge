"""Google Gemini Interactions API provider adapter for the KartAI assistant."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Sequence
from copy import deepcopy
from typing import Any

import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai._gaos.lib import compat_errors as gaos_errors

from app.assistant.config import GeminiSettings, get_gemini_settings
from app.assistant.permissions import (
    AssistantConfigurationError,
    AssistantError,
    AssistantProviderError,
    AssistantProviderRateLimitError,
    AssistantProviderTimeoutError,
)
from app.assistant.providers.base import ProviderToolCall, ProviderTurnResult
from app.assistant.registry import ToolDefinition, list_tools_for_role
from app.assistant.schemas import AssistantRole

logger = logging.getLogger(__name__)

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"([?&](?:key|api_key)=)[^&\s\"']+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(Bearer\s+)[^\s\"']+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"\b(?:AIza|sk-)[0-9A-Za-z_-]{8,}\b"), "[REDACTED]"),
)


def _sanitize_provider_message(raw: str | None) -> str:
    """Scrub any accidental credentials or query keys from provider error text."""
    if not raw:
        return "No provider error message supplied."
    cleaned = raw.strip()
    for pattern, replacement in _SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    if len(cleaned) > 500:
        return f"{cleaned[:497]}..."
    return cleaned


def _extract_api_error_details(
    exc: genai_errors.APIError,
) -> tuple[int | None, str | None, str]:
    raw_code = getattr(exc, "code", None)
    code = raw_code if isinstance(raw_code, int) else None

    raw_status = getattr(exc, "status", None)
    provider_status = raw_status.strip() if isinstance(raw_status, str) and raw_status.strip() else None

    raw_message = getattr(exc, "message", None)
    if not isinstance(raw_message, str) or not raw_message.strip():
        details = getattr(exc, "details", None)
        if isinstance(details, dict):
            nested = details.get("error") if isinstance(details.get("error"), dict) else details
            candidate = nested.get("message") if isinstance(nested, dict) else None
            raw_message = candidate if isinstance(candidate, str) else None
    if not isinstance(raw_message, str) or not raw_message.strip():
        raw_message = provider_status or f"Gemini APIError (HTTP {code})" if code else "Gemini APIError"

    return code, provider_status, _sanitize_provider_message(raw_message)


def _extract_gaos_api_error_details(
    exc: gaos_errors.APIError,
) -> tuple[int | None, str | None, str]:
    raw_code = getattr(exc, "status_code", None)
    code = raw_code if isinstance(raw_code, int) else None

    provider_status: str | None = None
    raw_message: str | None = None
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        nested = body.get("error") if isinstance(body.get("error"), dict) else body
        if isinstance(nested, dict):
            candidate_status = nested.get("status") or nested.get("code")
            if isinstance(candidate_status, str) and candidate_status.strip():
                provider_status = candidate_status.strip()
            candidate_msg = nested.get("message")
            if isinstance(candidate_msg, str) and candidate_msg.strip():
                raw_message = candidate_msg

    if not raw_message:
        msg_attr = getattr(exc, "message", None)
        if isinstance(msg_attr, str) and msg_attr.strip():
            raw_message = msg_attr
        elif str(exc).strip():
            raw_message = str(exc)
        else:
            raw_message = (
                provider_status
                or (f"Gemini APIError (HTTP {code})" if code else "Gemini APIError")
            )

    return code, provider_status, _sanitize_provider_message(raw_message)


def _classify_gemini_api_error(
    *,
    code: int | None,
    provider_status: str | None,
    provider_message: str,
    model: str,
) -> tuple[type[AssistantError], str, str]:
    """Map Gemini APIError metadata into domain exception, log category, and safe message."""
    lower_msg = provider_message.lower()
    upper_status = (provider_status or "").upper()

    if code in (408, 504) or upper_status == "DEADLINE_EXCEEDED" or "timed out" in lower_msg:
        return (
            AssistantProviderTimeoutError,
            "timeout",
            "The AI assistant timed out while waiting for Gemini.",
        )

    if code == 429 or upper_status == "RESOURCE_EXHAUSTED" or "rate limit" in lower_msg or "too many requests" in lower_msg:
        if any(token in lower_msg for token in ("quota", "billing", "exceeded")):
            return (
                AssistantProviderRateLimitError,
                "quota_exceeded",
                "Gemini API quota exceeded. Please check quota/billing or try again later.",
            )
        return (
            AssistantProviderRateLimitError,
            "rate_limit",
            "The AI assistant is temporarily rate-limited. Please try again shortly.",
        )

    if any(token in lower_msg for token in ("billing", "payment", "account is suspended")):
        return (
            AssistantConfigurationError,
            "billing",
            "Gemini billing or account access error. Verify project billing configuration.",
        )

    if (
        code == 404
        or upper_status == "NOT_FOUND"
        or (
            "model" in lower_msg
            and any(
                token in lower_msg
                for token in ("not found", "not supported", "does not exist", "unknown model")
            )
        )
    ):
        return (
            AssistantConfigurationError,
            "model_not_found",
            f"Configured Gemini model '{model}' was not found or is not supported.",
        )

    if (
        code in (401, 403)
        or upper_status in {"UNAUTHENTICATED", "PERMISSION_DENIED"}
        or any(
            token in lower_msg
            for token in ("api key", "api_key_invalid", "unauthorized", "unauthenticated", "invalid key")
        )
    ):
        return (
            AssistantConfigurationError,
            "authentication",
            "Gemini authentication failed. Verify GEMINI_API_KEY configuration.",
        )

    if (
        code in (500, 502, 503)
        or upper_status in {"UNAVAILABLE", "INTERNAL"}
        or any(
            token in lower_msg
            for token in ("service unavailable", "temporarily unavailable", "overloaded", "high demand")
        )
    ):
        status_note = f" (HTTP {code})" if code is not None else ""
        return (
            AssistantProviderError,
            "service_unavailable",
            f"Gemini service is temporarily unavailable{status_note}. Please try again shortly.",
        )

    status_note = f" (HTTP {code})" if code is not None else ""
    return (
        AssistantProviderError,
        "provider_api_error",
        f"Gemini provider failed{status_note} while generating a response.",
    )


def _log_gemini_failure(
    *,
    model: str,
    http_status: int | None,
    provider_status: str | None,
    error_category: str,
    provider_message: str,
    latency_ms: int | None = None,
) -> None:
    """Emit structured server-side logs without secrets, headers, or customer data."""
    logger.error(
        "Gemini request failed category=%s http_status=%s provider_status=%s model=%s latency_ms=%s message=%s",
        error_category,
        http_status,
        provider_status or "none",
        model,
        latency_ms,
        provider_message,
        extra={
            "provider": "gemini",
            "model": model,
            "http_status": http_status,
            "provider_status": provider_status,
            "error_category": error_category,
            "provider_message": provider_message,
            "latency_ms": latency_ms,
        },
    )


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
        if client is not None:
            self._client = client
        else:
            timeout_ms = max(1, int(round(self._settings.timeout_seconds * 1000)))
            http_options: dict[str, Any] = {"timeout": timeout_ms}
            if self._settings.fail_fast:
                # google-genai normalizes attempts=0->1 and _gaos treats max_retries=1 with
                # retry_connection_errors=True; disable retryable status codes and backoff delay.
                http_options["retry_options"] = {
                    "attempts": 1,
                    "initial_delay": 0.0,
                    "max_delay": 0.0,
                    "jitter": 0.0,
                    "http_status_codes": [599],
                }
            else:
                # Avoid retrying 429 rate-limit/quota errors into a misleading 30s 504 timeout.
                http_options["retry_options"] = {
                    "attempts": 2,
                    "http_status_codes": [408, 500, 502, 503, 504],
                }
            self._client = genai.Client(
                api_key=self._settings.api_key.get_secret_value(),
                http_options=http_options,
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
        started = time.perf_counter()

        try:
            interaction = await asyncio.wait_for(
                self._client.aio.interactions.create(
                    model=self._settings.model,
                    system_instruction=instructions,
                    input=gemini_input,
                    tools=gemini_tools,
                    store=False,
                    timeout=self._settings.timeout_seconds,
                ),
                timeout=self._settings.timeout_seconds,
            )
        except (
            asyncio.TimeoutError,
            TimeoutError,
            httpx.TimeoutException,
            gaos_errors.APITimeoutError,
        ) as exc:
            latency_ms = int(round((time.perf_counter() - started) * 1000))
            sanitized_msg = _sanitize_provider_message(str(exc) or "Request timed out.")
            _log_gemini_failure(
                model=self._settings.model,
                http_status=504,
                provider_status="DEADLINE_EXCEEDED",
                error_category="timeout",
                provider_message=sanitized_msg,
                latency_ms=latency_ms,
            )
            raise AssistantProviderTimeoutError(
                "The AI assistant timed out while waiting for Gemini."
            ) from exc
        except (httpx.RequestError, gaos_errors.APIConnectionError) as exc:
            latency_ms = int(round((time.perf_counter() - started) * 1000))
            sanitized_msg = _sanitize_provider_message(
                f"{type(exc).__name__}: {exc}"
            )
            _log_gemini_failure(
                model=self._settings.model,
                http_status=None,
                provider_status="NETWORK_ERROR",
                error_category="network_error",
                provider_message=sanitized_msg,
                latency_ms=latency_ms,
            )
            raise AssistantProviderError(
                "Unable to reach Gemini service."
            ) from exc
        except (genai_errors.APIError, gaos_errors.APIError) as exc:
            latency_ms = int(round((time.perf_counter() - started) * 1000))
            if isinstance(exc, gaos_errors.APIError):
                code, provider_status, provider_message = _extract_gaos_api_error_details(exc)
            else:
                code, provider_status, provider_message = _extract_api_error_details(exc)
            exc_cls, error_category, safe_message = _classify_gemini_api_error(
                code=code,
                provider_status=provider_status,
                provider_message=provider_message,
                model=self._settings.model,
            )
            _log_gemini_failure(
                model=self._settings.model,
                http_status=code,
                provider_status=provider_status,
                error_category=error_category,
                provider_message=provider_message,
                latency_ms=latency_ms,
            )
            raise exc_cls(safe_message) from exc
        except Exception as exc:  # noqa: BLE001
            latency_ms = int(round((time.perf_counter() - started) * 1000))
            sanitized_msg = _sanitize_provider_message(
                f"{type(exc).__name__}: {exc}"
            )
            _log_gemini_failure(
                model=self._settings.model,
                http_status=None,
                provider_status="UNEXPECTED_ERROR",
                error_category="unexpected_error",
                provider_message=sanitized_msg,
                latency_ms=latency_ms,
            )
            raise AssistantProviderError(
                "Gemini provider failed unexpectedly while generating a response."
            ) from exc

        latency_ms = int(round((time.perf_counter() - started) * 1000))
        if getattr(interaction, "status", None) == "failed":
            _log_gemini_failure(
                model=self._settings.model,
                http_status=None,
                provider_status="failed",
                error_category="interaction_failed",
                provider_message="Gemini interaction returned status='failed'.",
                latency_ms=latency_ms,
            )
            raise AssistantProviderError(
                "Gemini interaction failed to complete."
            )

        logger.info(
            "Gemini request succeeded model=%s latency_ms=%d",
            self._settings.model,
            latency_ms,
            extra={
                "provider": "gemini",
                "model": self._settings.model,
                "latency_ms": latency_ms,
            },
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
