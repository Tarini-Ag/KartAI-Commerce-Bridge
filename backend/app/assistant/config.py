"""Environment configuration loader for AI Assistant providers."""

from __future__ import annotations

import os
from typing import Literal

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.assistant.permissions import AssistantConfigurationError
from app.db.session import ENV_FILE

AssistantProviderName = Literal["openai", "gemini"]

DEFAULT_ASSISTANT_PROVIDER: AssistantProviderName = "openai"
DEFAULT_OPENAI_MODEL = "gpt-6-luna"
DEFAULT_OPENAI_TIMEOUT_SECONDS = 30.0
DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"
DEFAULT_GEMINI_TIMEOUT_SECONDS = 30.0
DEFAULT_SIMULATOR_GEMINI_TIMEOUT_SECONDS = 5.0
DEFAULT_MAX_TOOL_ITERATIONS = 5


class OpenAISettings(BaseModel):
    """Validated OpenAI provider settings with masked secret storage."""

    model_config = ConfigDict(frozen=True)

    api_key: SecretStr
    model: str = Field(default=DEFAULT_OPENAI_MODEL, min_length=1)
    timeout_seconds: float = Field(default=DEFAULT_OPENAI_TIMEOUT_SECONDS, gt=0.0, le=120.0)
    max_tool_iterations: int = Field(default=DEFAULT_MAX_TOOL_ITERATIONS, ge=1, le=10)


class GeminiSettings(BaseModel):
    """Validated Google Gemini provider settings with masked secret storage."""

    model_config = ConfigDict(frozen=True)

    api_key: SecretStr
    model: str = Field(default=DEFAULT_GEMINI_MODEL, min_length=1)
    timeout_seconds: float = Field(default=DEFAULT_GEMINI_TIMEOUT_SECONDS, gt=0.0, le=120.0)
    max_tool_iterations: int = Field(default=DEFAULT_MAX_TOOL_ITERATIONS, ge=1, le=10)
    fail_fast: bool = Field(default=False)


def _parse_timeout(env_var: str, default: float) -> float:
    raw_timeout = (os.getenv(env_var) or "").strip()
    try:
        timeout_seconds = float(raw_timeout) if raw_timeout else default
    except ValueError as exc:
        raise AssistantConfigurationError(
            f"{env_var} must be a valid positive number."
        ) from exc
    if timeout_seconds <= 0 or timeout_seconds > 120:
        raise AssistantConfigurationError(
            f"{env_var} must be between 0 and 120."
        )
    return timeout_seconds


def _parse_max_iterations() -> int:
    raw_max_iter = (os.getenv("ASSISTANT_MAX_TOOL_ITERATIONS") or "").strip()
    try:
        max_tool_iterations = (
            int(raw_max_iter) if raw_max_iter else DEFAULT_MAX_TOOL_ITERATIONS
        )
    except ValueError as exc:
        raise AssistantConfigurationError(
            "ASSISTANT_MAX_TOOL_ITERATIONS must be a valid positive integer."
        ) from exc
    if max_tool_iterations < 1 or max_tool_iterations > 10:
        raise AssistantConfigurationError(
            "ASSISTANT_MAX_TOOL_ITERATIONS must be between 1 and 10."
        )
    return max_tool_iterations


def get_selected_provider_name() -> AssistantProviderName:
    """Resolve the configured LLM provider from ASSISTANT_PROVIDER."""
    load_dotenv(dotenv_path=ENV_FILE)
    raw = (os.getenv("ASSISTANT_PROVIDER") or DEFAULT_ASSISTANT_PROVIDER).strip().lower()
    if raw == "openai":
        return "openai"
    if raw == "gemini":
        return "gemini"
    raise AssistantConfigurationError(
        f"Unsupported ASSISTANT_PROVIDER '{raw}'. Expected 'openai' or 'gemini'."
    )


def get_openai_settings() -> OpenAISettings:
    """Load OpenAI settings from environment/.env without exposing credentials."""
    load_dotenv(dotenv_path=ENV_FILE)

    raw_api_key = (os.getenv("OPENAI_API_KEY") or "").strip()
    if not raw_api_key:
        raise AssistantConfigurationError(
            "OPENAI_API_KEY is not configured. Set it in backend/.env or environment variables."
        )

    raw_model = (os.getenv("OPENAI_MODEL") or DEFAULT_OPENAI_MODEL).strip()
    model = raw_model or DEFAULT_OPENAI_MODEL

    return OpenAISettings(
        api_key=SecretStr(raw_api_key),
        model=model,
        timeout_seconds=_parse_timeout(
            "OPENAI_TIMEOUT_SECONDS", DEFAULT_OPENAI_TIMEOUT_SECONDS
        ),
        max_tool_iterations=_parse_max_iterations(),
    )


def get_gemini_settings() -> GeminiSettings:
    """Load Gemini settings from environment/.env without exposing credentials."""
    load_dotenv(dotenv_path=ENV_FILE)

    raw_api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not raw_api_key:
        raise AssistantConfigurationError(
            "GEMINI_API_KEY is not configured. Set it in backend/.env or environment variables."
        )

    raw_model = (os.getenv("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL).strip()
    model = raw_model or DEFAULT_GEMINI_MODEL

    return GeminiSettings(
        api_key=SecretStr(raw_api_key),
        model=model,
        timeout_seconds=_parse_timeout(
            "GEMINI_TIMEOUT_SECONDS", DEFAULT_GEMINI_TIMEOUT_SECONDS
        ),
        max_tool_iterations=_parse_max_iterations(),
    )


def get_simulator_gemini_timeout_seconds() -> float:
    """Resolve the WhatsApp Simulator Gemini response timeout (defaults to ~5s)."""
    load_dotenv(dotenv_path=ENV_FILE)
    return _parse_timeout(
        "WHATSAPP_SIMULATOR_GEMINI_TIMEOUT_SECONDS",
        DEFAULT_SIMULATOR_GEMINI_TIMEOUT_SECONDS,
    )


def get_simulator_gemini_settings() -> GeminiSettings:
    """Load fail-fast Gemini settings for the interactive WhatsApp simulator."""
    base = get_gemini_settings()
    return GeminiSettings(
        api_key=base.api_key,
        model=base.model,
        timeout_seconds=get_simulator_gemini_timeout_seconds(),
        max_tool_iterations=base.max_tool_iterations,
        fail_fast=True,
    )
