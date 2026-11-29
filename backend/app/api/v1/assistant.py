"""Seller-facing AI Assistant HTTP routes (v1)."""

from __future__ import annotations

import logging
import re
import time
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.v1.demo import resolve_configured_demo_store
from app.db import get_db
from app.models.ai_action_log import AIActionLog
from app.schemas.assistant import (
    SellerAssistantChatRequest,
    SellerAssistantChatResponse,
)

router = APIRouter(prefix="/assistant", tags=["assistant"])
logger = logging.getLogger(__name__)


def get_assistant_provider_override() -> Any:
    """Hook allowing tests to inject a deterministic mock AssistantProvider."""
    return None


def _record_seller_chat_audit(
    db: Session,
    *,
    store_id: uuid.UUID,
    message_chars: int,
    history_count: int,
    execution_status: str,
    result_summary: str | None = None,
    error_code: str | None = None,
    latency_ms: int | None = None,
) -> None:
    """Persist a secret-free AIActionLog entry for seller assistant execution."""
    try:
        db.add(
            AIActionLog(
                store_id=store_id,
                action_type="seller_assistant_chat",
                input_summary=(
                    f"role=seller; message_chars={message_chars}; history_len={history_count}"
                ),
                execution_status=execution_status,
                result_summary=result_summary,
                error_code=error_code,
                latency_ms=latency_ms,
            )
        )
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()


_SAFE_CONFIG_PREFIXES: tuple[str, ...] = (
    "GEMINI_API_KEY is not configured",
    "OPENAI_API_KEY is not configured",
    "Unsupported ASSISTANT_PROVIDER",
    "Gemini authentication failed",
    "OpenAI authentication failed",
    "Configured Gemini model",
    "Gemini billing",
)


def _safe_error_detail(exc: Exception, fallback: str) -> str:
    """Return safe, non-secret domain messages without leaking raw upstream exceptions."""
    text = str(exc).strip()
    if not text or len(text) > 240:
        return fallback
    text = re.sub(r"([?&](?:key|api_key)=)[^&\s\"']+", r"\1[REDACTED]", text, flags=re.IGNORECASE)
    text = re.sub(r"(Bearer\s+)[^\s\"']+", r"\1[REDACTED]", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(?:AIza|sk-)[0-9A-Za-z_-]{8,}\b", "[REDACTED]", text)
    return text


def _map_assistant_error(exc: Exception) -> tuple[int, str]:
    """Map AssistantError subclasses to safe HTTP status codes and buyer/seller messages."""
    from app.assistant.permissions import (
        AssistantConfigurationError,
        AssistantMaxIterationsError,
        AssistantNotFoundError,
        AssistantPermissionError,
        AssistantProviderError,
        AssistantProviderRateLimitError,
        AssistantProviderTimeoutError,
        AssistantValidationError,
    )

    if isinstance(exc, AssistantValidationError):
        return status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)
    if isinstance(exc, AssistantNotFoundError):
        return status.HTTP_404_NOT_FOUND, str(exc)
    if isinstance(exc, AssistantPermissionError):
        return status.HTTP_403_FORBIDDEN, str(exc)
    if isinstance(exc, AssistantConfigurationError):
        raw_text = str(exc).strip()
        if any(raw_text.startswith(prefix) for prefix in _SAFE_CONFIG_PREFIXES):
            return status.HTTP_503_SERVICE_UNAVAILABLE, raw_text
        return (
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Seller AI assistant provider is not configured or failed authentication.",
        )
    if isinstance(exc, AssistantProviderRateLimitError):
        return (
            status.HTTP_429_TOO_MANY_REQUESTS,
            _safe_error_detail(
                exc,
                "AI assistant provider is temporarily rate-limited. Please try again shortly.",
            ),
        )
    if isinstance(exc, AssistantProviderTimeoutError):
        return (
            status.HTTP_504_GATEWAY_TIMEOUT,
            _safe_error_detail(
                exc,
                "AI assistant provider timed out while generating a response.",
            ),
        )
    if isinstance(exc, (AssistantProviderError, AssistantMaxIterationsError)):
        return (
            status.HTTP_502_BAD_GATEWAY,
            _safe_error_detail(
                exc,
                "AI assistant provider failed to complete the request.",
            ),
        )
    return (
        status.HTTP_502_BAD_GATEWAY,
        "AI assistant failed to complete the request.",
    )


@router.post(
    "/seller/chat",
    response_model=SellerAssistantChatResponse,
    status_code=status.HTTP_200_OK,
)
async def seller_assistant_chat(
    payload: SellerAssistantChatRequest,
    db: Session = Depends(get_db),
    provider_override: Any = Depends(get_assistant_provider_override),
) -> SellerAssistantChatResponse:
    """Execute one seller assistant turn scoped strictly to the configured demo store.

    Development/demo endpoint only: disabled in production and without seller auth,
    requiring payload.store_id to match the server-configured active demo store.
    """
    from app.assistant.permissions import (
        AssistantError,
        AssistantNotFoundError,
        AssistantPermissionError,
        AssistantProviderError,
        AssistantValidationError,
    )
    from app.assistant.schemas import AssistantContext
    from app.assistant.seller_fallback import run_seller_deterministic_fallback
    from app.assistant.service import ConversationMessage, run_assistant_turn

    demo_store = resolve_configured_demo_store(db)
    if payload.store_id != demo_store.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Seller assistant access is restricted to the configured demo store.",
        )

    context = AssistantContext(store_id=demo_store.id, role="seller")
    history = [
        ConversationMessage(role=item.role, content=item.content)
        for item in payload.history
    ]
    started = time.perf_counter()

    try:
        result = await run_assistant_turn(
            db=db,
            context=context,
            user_message=payload.message,
            history=history,
            provider=provider_override,
        )
    except AssistantProviderError as provider_exc:
        provider_elapsed_ms = max(0, round((time.perf_counter() - started) * 1000))
        fallback_started = time.perf_counter()
        try:
            fallback_result = run_seller_deterministic_fallback(
                db=db,
                context=context,
                message=payload.message,
                provider_error=provider_exc,
                verified_store=demo_store,
            )
        except Exception as fallback_exc:  # noqa: BLE001
            total_elapsed_ms = max(0, round((time.perf_counter() - started) * 1000))
            logger.error(
                "Seller assistant fallback failed after provider error provider_error=%s fallback_error=%s latency_ms=%d",
                type(provider_exc).__name__,
                type(fallback_exc).__name__,
                total_elapsed_ms,
                extra={
                    "provider_error": type(provider_exc).__name__,
                    "fallback_error": type(fallback_exc).__name__,
                    "latency_ms": total_elapsed_ms,
                },
            )
            _record_seller_chat_audit(
                db,
                store_id=demo_store.id,
                message_chars=len(payload.message),
                history_count=len(payload.history),
                execution_status="failed",
                result_summary=(
                    f"mode=tool_fallback_failed; provider_error={type(provider_exc).__name__}; "
                    f"fallback_error={type(fallback_exc).__name__}"
                ),
                error_code=f"fallback:{type(fallback_exc).__name__}"[:64],
                latency_ms=total_elapsed_ms,
            )
            if isinstance(fallback_exc, AssistantPermissionError):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Database-backed fallback denied access: {fallback_exc}",
                ) from fallback_exc
            if isinstance(fallback_exc, AssistantNotFoundError):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Database-backed fallback store lookup failed: {fallback_exc}",
                ) from fallback_exc
            if isinstance(fallback_exc, AssistantValidationError):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"Database-backed fallback validation failed: {fallback_exc}",
                ) from fallback_exc
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=(
                    "Database-backed fallback failed while recovering from an upstream "
                    "AI provider error."
                ),
            ) from fallback_exc

        if fallback_result is not None:
            fallback_elapsed_ms = max(
                0, round((time.perf_counter() - fallback_started) * 1000)
            )
            total_elapsed_ms = max(0, round((time.perf_counter() - started) * 1000))
            tool_summary = ",".join(
                f"{trace.tool_name}:{trace.status}"
                for trace in fallback_result.tool_calls
            )
            logger.warning(
                "Seller assistant fallback executed provider_error=%s fallback_reason=%s provider_latency_ms=%d fallback_latency_ms=%d tools=%s",
                type(provider_exc).__name__,
                fallback_result.fallback_reason,
                provider_elapsed_ms,
                fallback_elapsed_ms,
                tool_summary,
                extra={
                    "provider_error": type(provider_exc).__name__,
                    "fallback_reason": fallback_result.fallback_reason,
                    "provider_latency_ms": provider_elapsed_ms,
                    "fallback_latency_ms": fallback_elapsed_ms,
                },
            )
            _record_seller_chat_audit(
                db,
                store_id=demo_store.id,
                message_chars=len(payload.message),
                history_count=len(payload.history),
                execution_status="succeeded",
                result_summary=(
                    f"mode=tool_fallback; provider={fallback_result.provider}; "
                    f"reason={fallback_result.fallback_reason}; "
                    f"provider_error={type(provider_exc).__name__}; "
                    f"tools={tool_summary or 'none'}"
                ),
                error_code=type(provider_exc).__name__[:64],
                latency_ms=total_elapsed_ms,
            )
            return SellerAssistantChatResponse.model_validate(
                fallback_result.model_dump()
            )

        _record_seller_chat_audit(
            db,
            store_id=demo_store.id,
            message_chars=len(payload.message),
            history_count=len(payload.history),
            execution_status="failed",
            result_summary="mode=llm_failed; fallback=not_applicable",
            error_code=type(provider_exc).__name__[:64],
            latency_ms=provider_elapsed_ms,
        )
        status_code, detail = _map_assistant_error(provider_exc)
        raise HTTPException(status_code=status_code, detail=detail) from provider_exc
    except AssistantError as exc:
        elapsed_ms = max(0, round((time.perf_counter() - started) * 1000))
        _record_seller_chat_audit(
            db,
            store_id=demo_store.id,
            message_chars=len(payload.message),
            history_count=len(payload.history),
            execution_status="failed",
            error_code=type(exc).__name__[:64],
            latency_ms=elapsed_ms,
        )
        status_code, detail = _map_assistant_error(exc)
        raise HTTPException(status_code=status_code, detail=detail) from exc

    elapsed_ms = max(0, round((time.perf_counter() - started) * 1000))
    tool_summary = ",".join(
        f"{trace.tool_name}:{trace.status}" for trace in result.tool_calls
    )
    _record_seller_chat_audit(
        db,
        store_id=demo_store.id,
        message_chars=len(payload.message),
        history_count=len(payload.history),
        execution_status="succeeded",
        result_summary=(
            f"mode=llm; provider={result.provider}; model={result.model}; "
            f"iterations={result.iterations}; tools={tool_summary or 'none'}"
        ),
        latency_ms=elapsed_ms,
    )
    response_payload = result.model_dump()
    response_payload["assistant_mode"] = "llm"
    return SellerAssistantChatResponse.model_validate(response_payload)
