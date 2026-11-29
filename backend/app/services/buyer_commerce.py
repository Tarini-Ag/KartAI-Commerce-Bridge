"""Shared read-only buyer commerce helpers (product search, tracking, assistant fallback)."""

from __future__ import annotations

import asyncio
import re
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.inventory import Inventory
from app.models.product import Product
from app.models.store import Store

_MAX_PRICE_PATTERN = re.compile(
    r"(?:under|below|less\s+than|max(?:imum)?|up\s*to|<=?)\s*(?:rs\.?|inr|₹|\$)?\s*(\d+(?:\.\d{1,2})?)",
    re.IGNORECASE,
)
_MIN_PRICE_PATTERN = re.compile(
    r"(?:over|above|more\s+than|min(?:imum)?|>=?)\s*(?:rs\.?|inr|₹|\$)?\s*(\d+(?:\.\d{1,2})?)",
    re.IGNORECASE,
)
ORDER_NUMBER_PATTERN = re.compile(r"\b((?:CHK|ORD)-[A-Z0-9-]+)\b", re.IGNORECASE)
ORDER_TRACKING_INTENT_PATTERN = re.compile(
    r"(?:\bwhere(?:'s|\s+is)\s+my\s+order\b|\btrack\s+(?:my\s+)?order\b|"
    r"\b(?:what(?:'s|\s+is)\s+(?:my\s+)?|check\s+(?:my\s+)?|show\s+(?:my\s+)?)?order\s+status\b|"
    r"\bstatus\s+of\s+my\s+order\b|\bcheck\s+my\s+order\b|"
    r"\b(?:my\s+)?(?:latest|recent|last)\s+order\b)",
    re.IGNORECASE,
)
_FILLER_PHRASES = re.compile(
    r"\b(?:please|show\s+me|show|find\s+me|find|search\s+for|search|looking\s+for|look\s+for|"
    r"do\s+you\s+have|have\s+you\s+got|got\s+any|any|can\s+i\s+see|i\s+want|want|buy|"
    r"products|product|items|item|catalogue|catalog|store|all|everything|the|me|for|in|stock|with|price|priced|rs|inr)\b",
    re.IGNORECASE,
)


def format_currency_amount(
    amount: Decimal | str | int | float,
    currency: str,
) -> str:
    """Format monetary totals cleanly for buyer messaging replies."""
    quantized = Decimal(str(amount)).quantize(Decimal("0.01"))
    if quantized == quantized.to_integral():
        amount_text = f"{quantized:,.0f}"
    else:
        amount_text = f"{quantized:,.2f}"
    if currency.upper() == "INR":
        return f"₹{amount_text}"
    return f"{currency} {amount_text}"


def format_tracked_order_reply(tracked: Any) -> str:
    """Render a buyer-safe order status message strictly from real DB order fields."""
    items_summary = ", ".join(
        f"{item.product_name} × {item.quantity}" for item in tracked.items
    )
    total_text = format_currency_amount(tracked.total_amount, tracked.currency)
    lines = [
        "Here is the current status of your order:",
        "",
        f"Order ID: #{tracked.order_number}",
    ]
    if items_summary:
        lines.append(f"Item: {items_summary}")
    lines.extend(
        [
            f"Total: {total_text}",
            f"Status: {str(tracked.status).capitalize()}",
        ]
    )
    return "\n".join(lines)


def classify_assistant_failure(exc: BaseException) -> str:
    """Classify LLM/assistant exceptions for secret-free structured logs."""
    from app.assistant.permissions import (
        AssistantConfigurationError,
        AssistantError,
        AssistantProviderError,
        AssistantProviderRateLimitError,
        AssistantProviderTimeoutError,
    )

    if isinstance(exc, (asyncio.TimeoutError, TimeoutError, AssistantProviderTimeoutError)):
        return "timeout"
    if isinstance(exc, AssistantProviderRateLimitError):
        return "rate_limit"
    if isinstance(exc, AssistantConfigurationError):
        return "configuration"
    if isinstance(exc, AssistantProviderError):
        return "provider_unavailable"
    if isinstance(exc, AssistantError):
        return "assistant_error"
    return "unexpected_error"


def resolve_buyer_assistant_provider(provider_override: Any) -> tuple[Any, float]:
    """Build bounded fail-fast Gemini provider for live buyer channels when Gemini is active."""
    from app.assistant.config import (
        get_selected_provider_name,
        get_simulator_gemini_settings,
        get_simulator_gemini_timeout_seconds,
    )
    from app.assistant.providers.gemini_provider import GeminiInteractionsProvider

    timeout_seconds = get_simulator_gemini_timeout_seconds()
    if provider_override is not None:
        return provider_override, timeout_seconds

    if get_selected_provider_name() == "gemini":
        sim_settings = get_simulator_gemini_settings()
        return GeminiInteractionsProvider(settings=sim_settings), sim_settings.timeout_seconds

    return None, timeout_seconds


def _parse_price_match(pattern: re.Pattern[str], text: str) -> tuple[Decimal | None, str]:
    match = pattern.search(text)
    if not match:
        return None, text
    try:
        value = Decimal(match.group(1)).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None, text
    stripped = f"{text[:match.start()]} {text[match.end():]}"
    return value, stripped


def extract_search_intent(
    message: str,
) -> tuple[str | None, Decimal | None, Decimal | None, bool]:
    """Extract normalized product search query, price bounds, and browse intent."""
    max_price, remaining = _parse_price_match(_MAX_PRICE_PATTERN, message)
    min_price, remaining = _parse_price_match(_MIN_PRICE_PATTERN, remaining)

    cleaned = _FILLER_PHRASES.sub(" ", remaining)
    cleaned = re.sub(r"[^\w\s-]", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    explicit_browse = bool(
        max_price is not None
        or min_price is not None
        or re.search(
            r"\b(?:show|find|search|product|products|item|items|catalog|catalogue|browse|list|earring|kurta|buy|price)\b",
            message,
            re.IGNORECASE,
        )
    )
    return (cleaned or None), min_price, max_price, explicit_browse


def run_buyer_catalog_search(
    db: Session,
    *,
    store_id: uuid.UUID,
    customer_id: uuid.UUID,
    raw_message: str,
    verified_store: Store | None = None,
) -> list[dict[str, Any]]:
    """Run a single live DB product+inventory search matching buyer query & price filters."""
    from app.api.v1.deps import escape_like
    from app.assistant.permissions import authorize_tool_call
    from app.assistant.schemas import AssistantContext, ProductSearchItem
    from app.assistant.tools import _derive_stock_status, _resolve_store

    buyer_ctx = AssistantContext(
        store_id=store_id,
        role="buyer",
        customer_id=customer_id,
    )
    authorize_tool_call(buyer_ctx, "search_products")
    _resolve_store(db, buyer_ctx, verified_store)

    query, min_price, max_price, _ = extract_search_intent(raw_message)
    if min_price is not None and max_price is not None and min_price > max_price:
        return []

    filters = [
        Product.store_id == store_id,
        Product.is_active.is_(True),
    ]
    if min_price is not None:
        filters.append(Product.price >= min_price)
    if max_price is not None:
        filters.append(Product.price <= max_price)

    multi_tokens: list[str] = []
    if query is not None:
        if " " in query:
            multi_tokens = [tok for tok in query.split() if len(tok) >= 3][:4]
        if len(multi_tokens) > 1:
            token_clauses = [
                or_(
                    Product.name.ilike(f"%{escape_like(tok)}%", escape="\\"),
                    Product.category.ilike(f"%{escape_like(tok)}%", escape="\\"),
                )
                for tok in multi_tokens
            ]
            filters.append(or_(*token_clauses))
            row_limit = 50
        else:
            escaped = escape_like(query)
            pattern = f"%{escaped}%"
            filters.append(
                or_(
                    Product.name.ilike(pattern, escape="\\"),
                    Product.category.ilike(pattern, escape="\\"),
                )
            )
            row_limit = 10
    else:
        row_limit = 10

    stmt = (
        select(Product, Inventory)
        .outerjoin(
            Inventory,
            (Inventory.product_id == Product.id)
            & (Inventory.store_id == Product.store_id),
        )
        .where(*filters)
        .order_by(Product.name.asc(), Product.id.asc())
        .limit(row_limit)
    )
    rows = db.execute(stmt).all()

    items: list[dict[str, Any]] = []
    for product, inventory in rows:
        avail = inventory.available_quantity if inventory is not None else None
        threshold = inventory.low_stock_threshold if inventory is not None else None
        serialized = ProductSearchItem(
            product_id=product.id,
            name=product.name,
            description=product.description,
            sku=product.sku,
            category=product.category,
            price=product.price,
            currency=product.currency,
            available_quantity=avail,
            stock_status=_derive_stock_status(avail, threshold),
        ).model_dump(mode="json")
        items.append(serialized)

    if len(multi_tokens) > 1 and items:
        lowered_tokens = [tok.lower() for tok in multi_tokens]
        all_match = [
            item
            for item in items
            if all(
                tok in f"{item['name']} {item.get('category') or ''}".lower()
                for tok in lowered_tokens
            )
        ]
        selected = all_match if all_match else items
        return selected[:10]

    return items
