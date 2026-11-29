"""Deterministic read-only database fallback for the Seller AI Assistant."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.assistant.permissions import (
    AssistantNotFoundError,
    AssistantPermissionError,
    AssistantProviderError,
    AssistantProviderRateLimitError,
    AssistantProviderTimeoutError,
    AssistantValidationError,
)
from app.assistant.registry import execute_tool
from app.assistant.schemas import (
    AssistantContext,
    GetLowStockProductsInput,
    GetLowStockProductsOutput,
    GetSalesSummaryInput,
    GetSalesSummaryOutput,
    GetTodaysOrdersInput,
    GetTodaysOrdersOutput,
)
from app.models.store import Store
from app.schemas.assistant import SellerAssistantToolTrace

FALLBACK_PROVIDER_NAME = "database_fallback"
FALLBACK_MODEL_NAME = "deterministic-seller-tools"

SellerFallbackIntent = Literal["todays_orders", "sales_summary", "low_stock"]
SellerFallbackReason = Literal["rate_limit", "timeout", "provider_unavailable"]

_REASON_LABELS: dict[SellerFallbackReason, str] = {
    "rate_limit": "Gemini API rate limit or quota reached",
    "timeout": "Gemini provider request timed out",
    "provider_unavailable": "Gemini provider temporarily unavailable",
}

_TODAYS_ORDERS_PATTERN = re.compile(
    r"\b(?:today'?s?|todays|received\s+today|orders?\s+today|how\s+many\s+orders?|orders?\s+received|recent\s+orders?|list\s+orders?|show\s+orders?)\b"
)
_ORDER_WORD_PATTERN = re.compile(r"\borders?\b")
_SALES_PATTERN = re.compile(
    r"\b(?:sales|revenue|turnover|earnings|realized\s+sales|income)\b"
)
_LOW_STOCK_PATTERN = re.compile(
    r"(?:\blow[\s-]+stock\b|\blow\s+on\s+stock\b|\brunning\s+low\b|\bout[\s-]+of[\s-]+stock\b|\blow\s+inventory\b|\bstock\s+alerts?\b|\binventory\s+alerts?\b|\brestock\b|\bshortages?\b|\bbelow\s+threshold\b|\bunder\s+threshold\b)"
)
_ALL_TIME_SALES_PATTERN = re.compile(r"\b(?:all[\s-]+time|overall)\b")
_TODAY_WORD_PATTERN = re.compile(r"\b(?:today'?s?|todays|daily)\b")


class SellerFallbackResult(BaseModel):
    """Structured deterministic fallback output matching SellerAssistantChatResponse."""

    role: Literal["seller"] = "seller"
    store_id: uuid.UUID
    provider: str = FALLBACK_PROVIDER_NAME
    model: str = FALLBACK_MODEL_NAME
    assistant_mode: Literal["tool_fallback"] = "tool_fallback"
    fallback_reason: SellerFallbackReason
    message: str
    iterations: int = 1
    tool_calls: list[SellerAssistantToolTrace] = Field(default_factory=list)


def classify_provider_fallback_reason(
    exc: AssistantProviderError,
) -> SellerFallbackReason:
    """Classify the upstream provider error into a safe fallback reason code."""
    if isinstance(exc, AssistantProviderRateLimitError):
        return "rate_limit"
    if isinstance(exc, AssistantProviderTimeoutError):
        return "timeout"
    return "provider_unavailable"


def match_seller_fallback_intents(message: str) -> list[SellerFallbackIntent]:
    """Identify which read-only seller tools can answer the seller message."""
    normalized = re.sub(r"\s+", " ", message.lower()).strip()
    if not normalized:
        return []

    intents: list[SellerFallbackIntent] = []

    if _ORDER_WORD_PATTERN.search(normalized) and (
        _TODAYS_ORDERS_PATTERN.search(normalized)
        or _TODAY_WORD_PATTERN.search(normalized)
        or "receive" in normalized
        or "status" in normalized
    ):
        intents.append("todays_orders")

    if _SALES_PATTERN.search(normalized):
        intents.append("sales_summary")

    if _LOW_STOCK_PATTERN.search(normalized):
        intents.append("low_stock")

    return intents


def _resolve_store_local_date(
    db: Session,
    *,
    store_id: uuid.UUID,
    verified_store: Store | None = None,
) -> datetime.date:
    store = (
        verified_store
        if verified_store is not None and verified_store.id == store_id
        else db.scalar(select(Store).where(Store.id == store_id))
    )
    if store is None:
        raise AssistantNotFoundError("Store not found.")
    try:
        tz = ZoneInfo(store.timezone)
    except ZoneInfoNotFoundError as exc:
        raise AssistantValidationError(
            f"Store timezone '{store.timezone}' is invalid."
        ) from exc
    return datetime.now(timezone.utc).astimezone(tz).date()


def _format_money(currency: str, amount: Decimal) -> str:
    quantized = Decimal(amount).quantize(Decimal("0.01"))
    if currency.upper() == "INR":
        return f"₹{quantized:,.2f}"
    return f"{currency} {quantized:,.2f}"


def _format_todays_orders_section(output: GetTodaysOrdersOutput) -> str:
    header = (
        f"Orders received today ({output.local_date.isoformat()}, "
        f"{output.store_timezone}): {output.total_orders} order(s)."
    )
    if output.total_orders == 0 or not output.orders:
        return header

    lines = [header]
    for item in output.orders[:10]:
        lines.append(
            f"- {item.order_number} · {item.status} · {item.item_count} item(s) · "
            f"{_format_money(item.currency, item.total_amount)}"
        )
    if output.total_orders > len(output.orders[:10]):
        lines.append(
            f"- Showing {len(output.orders[:10])} of {output.total_orders} orders received today."
        )
    return "\n".join(lines)


def _format_sales_summary_section(output: GetSalesSummaryOutput) -> str:
    if output.start_date is not None and output.start_date == output.end_date:
        period_label = f"Today's sales summary ({output.start_date.isoformat()}, {output.store_timezone})"
    elif output.start_date is not None or output.end_date is not None:
        start_text = output.start_date.isoformat() if output.start_date else "start"
        end_text = output.end_date.isoformat() if output.end_date else "present"
        period_label = f"Sales summary ({start_text} to {end_text}, {output.store_timezone})"
    else:
        period_label = f"Sales summary (all time, {output.store_timezone})"

    if output.sales_by_currency:
        revenue_text = ", ".join(
            f"{_format_money(row.currency, row.total_sales)} across {row.order_count} successful order(s)"
            for row in output.sales_by_currency
        )
    else:
        revenue_text = "0.00 (no confirmed, paid, or fulfilled orders)"

    return "\n".join(
        [
            f"{period_label}:",
            f"- Realized sales (confirmed/paid/fulfilled): {revenue_text}",
            (
                f"- Order breakdown: {output.total_orders_matched} total · "
                f"{output.successful_order_count} realized · "
                f"{output.pending_order_count} pending (excluded from realized sales) · "
                f"{output.cancelled_or_refunded_count} cancelled/refunded (excluded)"
            ),
        ]
    )


def _format_low_stock_section(output: GetLowStockProductsOutput) -> str:
    if output.total == 0 or not output.items:
        return "Low-stock products: 0 active products are at or below their low-stock threshold."

    lines = [
        f"Low-stock products: {output.total} product(s) at or below their configured threshold:"
    ]
    for item in output.items[:15]:
        status_note = "out of stock" if item.available_quantity == 0 else "low stock"
        lines.append(
            f"- {item.name} (SKU {item.sku}): {item.available_quantity} left "
            f"(threshold {item.low_stock_threshold}, {status_note})"
        )
    if output.total > len(output.items[:15]):
        lines.append(
            f"- Showing {len(output.items[:15])} of {output.total} low-stock products."
        )
    return "\n".join(lines)


def run_seller_deterministic_fallback(
    *,
    db: Session,
    context: AssistantContext,
    message: str,
    provider_error: AssistantProviderError,
    verified_store: Store | None = None,
) -> SellerFallbackResult | None:
    """Execute read-only seller tools directly when Gemini fails on supported queries."""
    if context.role != "seller":
        raise AssistantPermissionError(
            "Seller deterministic fallback cannot run in non-seller context."
        )

    intents = match_seller_fallback_intents(message)
    if not intents:
        return None

    normalized = message.lower()
    reason = classify_provider_fallback_reason(provider_error)
    local_today = _resolve_store_local_date(
        db,
        store_id=context.store_id,
        verified_store=verified_store,
    )

    sections: list[str] = []
    traces: list[SellerAssistantToolTrace] = []

    for index, intent in enumerate(intents, start=1):
        call_id = f"fallback_{index}"
        if intent == "todays_orders":
            raw_out = execute_tool(
                db,
                context,
                "get_todays_orders",
                GetTodaysOrdersInput(),
            )
            assert isinstance(raw_out, GetTodaysOrdersOutput)
            sections.append(_format_todays_orders_section(raw_out))
            traces.append(
                SellerAssistantToolTrace(
                    call_id=call_id,
                    tool_name="get_todays_orders",
                    status="executed",
                )
            )
        elif intent == "sales_summary":
            use_all_time = bool(
                _ALL_TIME_SALES_PATTERN.search(normalized)
                and not _TODAY_WORD_PATTERN.search(normalized)
            )
            sales_input = (
                GetSalesSummaryInput()
                if use_all_time
                else GetSalesSummaryInput(
                    start_date=local_today,
                    end_date=local_today,
                )
            )
            raw_out = execute_tool(
                db,
                context,
                "get_sales_summary",
                sales_input,
            )
            assert isinstance(raw_out, GetSalesSummaryOutput)
            sections.append(_format_sales_summary_section(raw_out))
            traces.append(
                SellerAssistantToolTrace(
                    call_id=call_id,
                    tool_name="get_sales_summary",
                    status="executed",
                )
            )
        elif intent == "low_stock":
            include_inactive = "inactive" in normalized
            raw_out = execute_tool(
                db,
                context,
                "get_low_stock_products",
                GetLowStockProductsInput(include_inactive=include_inactive),
            )
            assert isinstance(raw_out, GetLowStockProductsOutput)
            sections.append(_format_low_stock_section(raw_out))
            traces.append(
                SellerAssistantToolTrace(
                    call_id=call_id,
                    tool_name="get_low_stock_products",
                    status="executed",
                )
            )

    reason_text = _REASON_LABELS[reason]
    formatted_message = "\n\n".join(
        [
            f"Database-backed fallback ({reason_text}; live read-only store query):",
            *sections,
        ]
    )

    return SellerFallbackResult(
        store_id=context.store_id,
        fallback_reason=reason,
        message=formatted_message,
        tool_calls=traces,
    )
