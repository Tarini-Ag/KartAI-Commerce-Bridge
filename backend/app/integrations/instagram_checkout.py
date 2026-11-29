"""Isolated Instagram DM multi-turn checkout flow reusing storefront order & inventory logic."""

from __future__ import annotations

import re
import uuid
from decimal import Decimal
from typing import Any, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.v1.deps import escape_like
from app.api.v1.storefront import execute_storefront_checkout
from app.integrations.instagram_client import (
    MAX_INSTAGRAM_TEXT_BYTES,
    truncate_utf8_text,
)
from app.models.channel import Channel
from app.models.conversation import Conversation
from app.models.customer import Customer
from app.models.inventory import Inventory
from app.models.product import Product
from app.models.store import Store
from app.schemas.customer import normalize_customer_phone
from app.schemas.storefront import (
    StorefrontCheckoutItemRequest,
    StorefrontCheckoutRequest,
)
from app.services.buyer_commerce import (
    ORDER_NUMBER_PATTERN,
    ORDER_TRACKING_INTENT_PATTERN,
    format_currency_amount,
)

_WORD_NUMBERS: dict[str, int] = {
    "a": 1,
    "an": 1,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}

_PURCHASE_INTENT_PATTERN = re.compile(
    r"^\s*(?:please\s+|hi\s*,?\s+|hello\s*,?\s+)?"
    r"(?:i(?:'d|\s+would)?\s+like\s+to\s+(?:buy|order|purchase)|"
    r"i\s+want\s+to\s+(?:buy|order|purchase)|"
    r"i\s+want|i\s+need|get\s+me|send\s+me|can\s+i\s+(?:buy|order|get)|"
    r"buy|order|purchase)\s+(.+?)\s*$",
    re.IGNORECASE,
)

_QTY_PREFIX_PATTERN = re.compile(
    r"^(\d+|a|an|one|two|three|four|five|six|seven|eight|nine|ten)\b\s*(?:pcs|pieces|units|nos|x)?\s*(.+)$",
    re.IGNORECASE,
)

_CONFIRM_WORDS = frozenset(
    {
        "yes",
        "y",
        "confirm",
        "confirmed",
        "confirm order",
        "place order",
        "yes confirm",
        "ok confirm",
        "proceed",
        "book it",
    }
)

_CANCEL_WORDS = frozenset(
    {"cancel", "cancel order", "no", "stop", "nevermind", "never mind", "abort"}
)

_PHONE_CANDIDATE_PATTERN = re.compile(
    r"(?<!\d)(\+?[0-9][0-9\s().-]{5,18}[0-9])(?!\d)"
)

_SHORT_DIGITS_ONLY_PATTERN = re.compile(r"^\+?[0-9\s().-]{2,20}$")

_LABELED_NAME_PATTERN = re.compile(r"^(?:full\s+)?name\s*:\s*(.+)$", re.IGNORECASE)
_LABELED_PHONE_PATTERN = re.compile(
    r"^(?:phone|mobile|contact|phone\s*number|mobile\s*number)\s*:\s*(.+)$",
    re.IGNORECASE,
)
_LABELED_ADDRESS_PATTERN = re.compile(
    r"^(?:delivery\s*)?address\s*:\s*(.+)$",
    re.IGNORECASE,
)

_PRODUCT_FILLER_NOISE = re.compile(
    r"\b(?:please|for\s+me|right\s+now|now|today)\b",
    re.IGNORECASE,
)


class InstagramCheckoutDraft(BaseModel):
    """Serializable multi-turn checkout state stored inside Message.payload_json."""

    model_config = ConfigDict(frozen=True)

    stage: Literal["collecting_details", "awaiting_confirmation"]
    checkout_token: uuid.UUID
    product_id: uuid.UUID
    product_name: str
    quantity: int
    unit_price: str
    currency: str
    buyer_name: str | None = None
    phone: str | None = None
    delivery_address: str | None = None

    @property
    def total_amount(self) -> Decimal:
        return (Decimal(self.unit_price) * self.quantity).quantize(Decimal("0.01"))


def load_checkout_draft_from_payload(
    payload_json: dict[str, Any] | None,
) -> InstagramCheckoutDraft | None:
    """Safely deserialize checkout_state from an outbound Message.payload_json."""
    if not isinstance(payload_json, dict):
        return None
    raw_state = payload_json.get("checkout_state")
    if not isinstance(raw_state, dict):
        return None
    try:
        return InstagramCheckoutDraft.model_validate(raw_state)
    except Exception:  # noqa: BLE001
        return None


def _normalize_control_phrase(text: str) -> str:
    cleaned = re.sub(r"[^\w\s]", " ", text.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def is_explicit_confirm(text: str) -> bool:
    return _normalize_control_phrase(text) in _CONFIRM_WORDS


def is_explicit_cancel(text: str) -> bool:
    return _normalize_control_phrase(text) in _CANCEL_WORDS


def extract_purchase_intent(text: str) -> tuple[str, int] | None:
    """Return (product_query, quantity) when message expresses concrete purchase intent."""
    cleaned = text.strip()
    if not cleaned:
        return None
    if ORDER_NUMBER_PATTERN.search(cleaned) or ORDER_TRACKING_INTENT_PATTERN.search(cleaned):
        return None

    match = _PURCHASE_INTENT_PATTERN.match(cleaned)
    if not match:
        return None

    remainder = match.group(1).strip(" .!?")
    remainder = _PRODUCT_FILLER_NOISE.sub(" ", remainder)
    remainder = re.sub(r"\s+", " ", remainder).strip(" .!?,")
    if not remainder:
        return None

    if re.fullmatch(
        r"(?:an?\s+order|something|products?|items?|online|here)",
        remainder,
        re.IGNORECASE,
    ):
        return None

    quantity = 1
    product_query = remainder
    qty_match = _QTY_PREFIX_PATTERN.match(remainder)
    if qty_match:
        raw_qty = qty_match.group(1).lower()
        parsed_qty = int(raw_qty) if raw_qty.isdigit() else _WORD_NUMBERS.get(raw_qty, 1)
        if 1 <= parsed_qty <= 100:
            quantity = parsed_qty
            product_query = qty_match.group(2).strip(" .!?,")

    if product_query.lower().startswith("of "):
        product_query = product_query[3:].strip()

    if not product_query:
        return None
    return product_query, quantity


def _resolve_store_products(
    db: Session,
    *,
    store_id: uuid.UUID,
    product_query: str,
) -> list[tuple[Product, Inventory | None]]:
    """Match active store products using exact, substring, and token matching."""
    cleaned = product_query.strip()
    if not cleaned:
        return []

    base_stmt = (
        select(Product, Inventory)
        .outerjoin(
            Inventory,
            (Inventory.product_id == Product.id)
            & (Inventory.store_id == Product.store_id),
        )
        .where(
            Product.store_id == store_id,
            Product.is_active.is_(True),
        )
    )

    exact_rows = list(
        db.execute(
            base_stmt.where(
                or_(
                    func.lower(Product.name) == cleaned.lower(),
                    func.lower(Product.sku) == cleaned.lower(),
                )
            )
            .order_by(Product.name.asc())
            .limit(5)
        ).all()
    )
    if exact_rows:
        return [(p, inv) for p, inv in exact_rows]

    escaped = escape_like(cleaned)
    pattern = f"%{escaped}%"
    substr_rows = list(
        db.execute(
            base_stmt.where(
                or_(
                    Product.name.ilike(pattern, escape="\\"),
                    Product.category.ilike(pattern, escape="\\"),
                )
            )
            .order_by(Product.name.asc())
            .limit(10)
        ).all()
    )
    if substr_rows:
        return [(p, inv) for p, inv in substr_rows]

    tokens = [tok for tok in cleaned.split() if len(tok) >= 3][:4]
    if len(tokens) > 1:
        token_clauses = [
            or_(
                Product.name.ilike(f"%{escape_like(tok)}%", escape="\\"),
                Product.category.ilike(f"%{escape_like(tok)}%", escape="\\"),
            )
            for tok in tokens
        ]
        candidate_rows = list(
            db.execute(
                base_stmt.where(or_(*token_clauses))
                .order_by(Product.name.asc())
                .limit(20)
            ).all()
        )
        lowered = [tok.lower() for tok in tokens]
        strong_matches = [
            (p, inv)
            for p, inv in candidate_rows
            if all(tok in f"{p.name} {p.category or ''}".lower() for tok in lowered)
        ]
        if strong_matches:
            return strong_matches[:10]
        return [(p, inv) for p, inv in candidate_rows[:5]]

    return []


def _format_missing_details_prompt(draft: InstagramCheckoutDraft) -> str:
    missing: list[str] = []
    if not draft.buyer_name:
        missing.append("full name")
    if not draft.phone:
        missing.append("phone number")
    if not draft.delivery_address:
        missing.append("delivery address")

    unit_text = format_currency_amount(draft.unit_price, draft.currency)
    total_text = format_currency_amount(draft.total_amount, draft.currency)
    missing_text = ", ".join(missing)

    lines = [
        f"Item: {draft.product_name} × {draft.quantity}",
        f"Unit Price: {unit_text}",
        f"Total: {total_text}",
        "",
    ]
    collected: list[str] = []
    if draft.buyer_name:
        collected.append(f"Name: {draft.buyer_name}")
    if draft.phone:
        collected.append(f"Phone: {draft.phone}")
    if draft.delivery_address:
        collected.append(f"Address: {draft.delivery_address}")
    if collected:
        lines.extend(collected)
        lines.append("")

    lines.append(f"Please reply with your {missing_text} (or reply CANCEL to cancel).")
    return truncate_utf8_text("\n".join(lines), max_bytes=MAX_INSTAGRAM_TEXT_BYTES)


def _format_final_summary_prompt(draft: InstagramCheckoutDraft) -> str:
    unit_text = format_currency_amount(draft.unit_price, draft.currency)
    total_text = format_currency_amount(draft.total_amount, draft.currency)
    lines = [
        "Final Order Summary:",
        f"Item: {draft.product_name} × {draft.quantity}",
        f"Unit Price: {unit_text}",
        f"Total: {total_text}",
        f"Name: {draft.buyer_name}",
        f"Phone: {draft.phone}",
        f"Delivery Address: {draft.delivery_address}",
        "",
        "Reply CONFIRM or YES to place your order, or reply CANCEL to cancel.",
    ]
    return truncate_utf8_text("\n".join(lines), max_bytes=MAX_INSTAGRAM_TEXT_BYTES)


def _merge_buyer_details(
    text: str,
    draft: InstagramCheckoutDraft,
) -> tuple[InstagramCheckoutDraft, str | None]:
    """Parse name, phone, and delivery address from a single or multi-turn DM reply."""
    cleaned = text.strip()
    if not cleaned:
        return draft, None

    buyer_name = draft.buyer_name
    phone = draft.phone
    delivery_address = draft.delivery_address

    lines = [line.strip() for line in cleaned.splitlines() if line.strip()]
    unlabeled_lines: list[str] = []
    labeled_hit = False

    for line in lines:
        name_m = _LABELED_NAME_PATTERN.match(line)
        if name_m:
            val = name_m.group(1).strip()
            if val:
                buyer_name = val[:255]
                labeled_hit = True
            continue

        phone_m = _LABELED_PHONE_PATTERN.match(line)
        if phone_m:
            raw_phone = phone_m.group(1).strip()
            try:
                normalized = normalize_customer_phone(raw_phone)
            except ValueError as exc:
                return draft, str(exc)
            if normalized is None:
                return draft, "Phone number cannot be blank."
            phone = normalized
            labeled_hit = True
            continue

        addr_m = _LABELED_ADDRESS_PATTERN.match(line)
        if addr_m:
            val = addr_m.group(1).strip()
            if val:
                delivery_address = val[:1000]
                labeled_hit = True
            continue

        unlabeled_lines.append(line)

    if unlabeled_lines and not labeled_hit:
        combined = "\n".join(unlabeled_lines)
        phone_match = _PHONE_CANDIDATE_PATTERN.search(combined)
        if phone_match and not phone:
            try:
                normalized_phone = normalize_customer_phone(phone_match.group(1))
            except ValueError as exc:
                return draft, str(exc)
            if normalized_phone is not None:
                phone = normalized_phone
                before = combined[: phone_match.start()].strip(" \t\r\n,-;:")
                after = combined[phone_match.end() :].strip(" \t\r\n,-;:")
                if before and not buyer_name:
                    buyer_name = before.splitlines()[0].strip(" ,")[:255]
                    extra_before = [ln.strip() for ln in before.splitlines()[1:] if ln.strip()]
                    if extra_before and not delivery_address:
                        joined_extra = ", ".join(extra_before)
                        after = f"{joined_extra}, {after}".strip(", ") if after else joined_extra
                if after and not delivery_address:
                    delivery_address = re.sub(r"\s*\n+\s*", ", ", after).strip(" ,")[:1000]
                elif before and buyer_name and not delivery_address and buyer_name != before:
                    delivery_address = before[:1000]
        elif not phone and _SHORT_DIGITS_ONLY_PATTERN.fullmatch(cleaned):
            try:
                normalize_customer_phone(cleaned)
            except ValueError as exc:
                return draft, str(exc)
        elif len(unlabeled_lines) >= 2 and not buyer_name and not delivery_address:
            buyer_name = unlabeled_lines[0][:255]
            delivery_address = ", ".join(unlabeled_lines[1:])[:1000]
        elif not buyer_name:
            # Handle single-line comma-separated "Name, Address" only when both are still needed
            if "," in cleaned and phone:
                first_part, rest = cleaned.split(",", 1)
                if first_part.strip() and rest.strip():
                    buyer_name = first_part.strip()[:255]
                    if not delivery_address:
                        delivery_address = rest.strip()[:1000]
                else:
                    buyer_name = cleaned[:255]
            else:
                buyer_name = cleaned[:255]
        elif not delivery_address:
            delivery_address = re.sub(r"\s*\n+\s*", ", ", combined)[:1000]

    updated = draft.model_copy(
        update={
            "buyer_name": buyer_name,
            "phone": phone,
            "delivery_address": delivery_address,
        }
    )
    return updated, None


def _check_live_stock(
    db: Session,
    *,
    store_id: uuid.UUID,
    product_id: uuid.UUID,
    quantity: int,
) -> tuple[Product | None, int | None, str | None]:
    row = db.execute(
        select(Product, Inventory)
        .outerjoin(
            Inventory,
            (Inventory.product_id == Product.id)
            & (Inventory.store_id == Product.store_id),
        )
        .where(
            Product.store_id == store_id,
            Product.id == product_id,
        )
    ).first()
    if row is None:
        return None, None, "This product is no longer available in this store."
    product, inventory = row
    if not product.is_active:
        return product, None, f"{product.name} is currently inactive and cannot be ordered."
    if inventory is None:
        return product, None, f"{product.name} does not have an active inventory record yet."
    if inventory.available_quantity < quantity:
        if inventory.available_quantity <= 0:
            return product, 0, f"{product.name} is currently out of stock (0 available)."
        return (
            product,
            inventory.available_quantity,
            f"Only {inventory.available_quantity} unit(s) of {product.name} are currently in stock (you requested {quantity}).",
        )
    return product, inventory.available_quantity, None


def _place_instagram_dm_order(
    db: Session,
    *,
    store: Store,
    channel: Channel,
    conversation: Conversation,
    customer: Customer,
    draft: InstagramCheckoutDraft,
) -> tuple[str, InstagramCheckoutDraft | None, str, dict[str, Any]]:
    """Execute real DB checkout via execute_storefront_checkout after explicit confirmation."""
    assert draft.buyer_name and draft.phone and draft.delivery_address

    # Ensure customer.phone is uniquely bound to this igsid customer (never hijack another customer)
    phone_owner = db.scalar(
        select(Customer.id).where(
            Customer.store_id == store.id,
            Customer.phone == draft.phone,
            Customer.id != customer.id,
        )
    )
    if phone_owner is not None:
        return (
            truncate_utf8_text(
                "This phone number is already registered to a different customer in this store. "
                "Please reply with a different phone number (e.g., Phone: +91...) or complete checkout on our storefront."
            ),
            draft.model_copy(update={"stage": "collecting_details", "phone": None}),
            "checkout_phone_conflict",
            {"action": "phone_conflict"},
        )

    customer.name = draft.buyer_name
    if customer.phone != draft.phone:
        customer.phone = draft.phone
    merged_meta = dict(customer.metadata_json or {})
    merged_meta["verified_buyer_name"] = draft.buyer_name
    merged_meta["delivery_address"] = draft.delivery_address
    customer.metadata_json = merged_meta
    db.flush()

    checkout_request = StorefrontCheckoutRequest(
        checkout_token=draft.checkout_token,
        name=draft.buyer_name,
        phone=draft.phone,
        email=customer.email,
        delivery_address=draft.delivery_address,
        items=[
            StorefrontCheckoutItemRequest(
                product_id=draft.product_id,
                quantity=draft.quantity,
            )
        ],
    )

    try:
        order_result, created_new = execute_storefront_checkout(
            db,
            store_id=store.id,
            payload=checkout_request,
            channel_id=channel.id,
            conversation_id=conversation.id,
            verified_store=store,
            verified_customer=customer,
            verified_channel=channel,
            verified_conversation=conversation,
        )
    except HTTPException as exc:
        detail = str(exc.detail)
        return (
            truncate_utf8_text(
                f"Could not complete your order: {detail} No order was placed."
            ),
            None,
            "checkout_rejected",
            {"action": "checkout_rejected", "http_status": exc.status_code},
        )

    items_summary = ", ".join(
        f"{item.product_name} × {item.quantity}" for item in order_result.items
    )
    total_text = format_currency_amount(
        order_result.total_amount, order_result.currency
    )
    confirmation_reply = "\n".join(
        [
            "Your order has been placed successfully!",
            "",
            f"Order ID: #{order_result.order_number}",
            f"Item: {items_summary}",
            f"Total: {total_text}",
            f"Delivery Address: {draft.delivery_address}",
            f"Status: {str(order_result.status).capitalize()}",
            "",
            "Thank you for shopping with us! Reply anytime to check your order status.",
        ]
    )
    return (
        truncate_utf8_text(confirmation_reply),
        None,
        "checkout_confirmed",
        {
            "action": "order_created" if created_new else "order_replayed",
            "order_id": str(order_result.order_id),
            "order_number": order_result.order_number,
            "order_status": str(order_result.status),
        },
    )


def handle_instagram_checkout_turn(
    *,
    db: Session,
    store: Store,
    channel: Channel,
    conversation: Conversation,
    customer: Customer,
    active_draft: InstagramCheckoutDraft | None,
    message_text: str,
) -> tuple[str, str, dict[str, Any], InstagramCheckoutDraft | None] | None:
    """Handle multi-turn IG DM checkout when an order draft is active or buyer requests to buy.

    Returns None when the message is not part of a checkout flow (allowing normal search/tracking/LLM).
    """
    cleaned = message_text.strip()
    if not cleaned:
        return None

    # Allow explicit order tracking queries even if a draft exists
    if ORDER_NUMBER_PATTERN.search(cleaned) or ORDER_TRACKING_INTENT_PATTERN.search(cleaned):
        return None

    if active_draft is not None:
        if is_explicit_cancel(cleaned):
            return (
                "Your order request has been cancelled. No order was placed.",
                "checkout_cancelled",
                {"action": "checkout_cancelled"},
                None,
            )

        if active_draft.stage == "awaiting_confirmation":
            if is_explicit_confirm(cleaned):
                reply, next_draft, mode, meta = _place_instagram_dm_order(
                    db=db,
                    store=store,
                    channel=channel,
                    conversation=conversation,
                    customer=customer,
                    draft=active_draft,
                )
                return reply, mode, meta, next_draft

            # Allow updating details cleanly with labeled fields if buyer edits before confirming
            if (
                _LABELED_NAME_PATTERN.match(cleaned)
                or _LABELED_PHONE_PATTERN.match(cleaned)
                or _LABELED_ADDRESS_PATTERN.match(cleaned)
            ):
                updated_draft, err_msg = _merge_buyer_details(cleaned, active_draft)
                if err_msg:
                    return (
                        truncate_utf8_text(f"{err_msg}\n\n{_format_final_summary_prompt(active_draft)}"),
                        "checkout_awaiting_confirmation",
                        {"action": "validation_error"},
                        active_draft,
                    )
                return (
                    _format_final_summary_prompt(updated_draft),
                    "checkout_awaiting_confirmation",
                    {"action": "summary_updated"},
                    updated_draft,
                )

            return (
                _format_final_summary_prompt(active_draft),
                "checkout_awaiting_confirmation",
                {"action": "require_explicit_confirm"},
                active_draft,
            )

        # Stage == collecting_details
        if is_explicit_confirm(cleaned):
            return (
                truncate_utf8_text(
                    "Please provide your remaining order details before confirming.\n\n"
                    f"{_format_missing_details_prompt(active_draft)}"
                ),
                "checkout_collecting_details",
                {"action": "missing_details_before_confirm"},
                active_draft,
            )

        updated_draft, err_msg = _merge_buyer_details(cleaned, active_draft)
        if err_msg:
            return (
                truncate_utf8_text(f"{err_msg}\n\n{_format_missing_details_prompt(active_draft)}"),
                "checkout_collecting_details",
                {"action": "validation_error"},
                active_draft,
            )

        if (
            updated_draft.buyer_name
            and updated_draft.phone
            and updated_draft.delivery_address
        ):
            _, _, stock_err = _check_live_stock(
                db,
                store_id=store.id,
                product_id=updated_draft.product_id,
                quantity=updated_draft.quantity,
            )
            if stock_err:
                return (
                    truncate_utf8_text(f"{stock_err} Order cancelled."),
                    "checkout_insufficient_stock",
                    {"action": "insufficient_stock"},
                    None,
                )
            ready_draft = updated_draft.model_copy(
                update={"stage": "awaiting_confirmation"}
            )
            return (
                _format_final_summary_prompt(ready_draft),
                "checkout_awaiting_confirmation",
                {"action": "awaiting_confirmation"},
                ready_draft,
            )

        return (
            _format_missing_details_prompt(updated_draft),
            "checkout_collecting_details",
            {"action": "collecting_details"},
            updated_draft,
        )

    # No active draft yet: check if buyer expressed concrete purchase intent
    purchase = extract_purchase_intent(cleaned)
    if purchase is None:
        return None

    product_query, quantity = purchase
    matches = _resolve_store_products(
        db,
        store_id=store.id,
        product_query=product_query,
    )
    if not matches:
        return (
            truncate_utf8_text(
                f"No active product matching '{product_query}' was found in {store.name}. "
                'Reply with the exact product name or ask "Show me all products".'
            ),
            "checkout_product_not_found",
            {"action": "product_not_found"},
            None,
        )

    if len(matches) > 1:
        options = "\n".join(
            f"{idx}. {prod.name} — {format_currency_amount(prod.price, prod.currency)} "
            f"({inv.available_quantity if inv is not None else 0} in stock)"
            for idx, (prod, inv) in enumerate(matches[:5], start=1)
        )
        return (
            truncate_utf8_text(
                f"Multiple products matched '{product_query}':\n{options}\n\n"
                f'Please reply with the exact product name (e.g., "I want {quantity} {matches[0][0].name}").'
            ),
            "checkout_disambiguation",
            {"action": "multiple_matches", "match_count": len(matches)},
            None,
        )

    product, _ = matches[0]
    _, _, stock_err = _check_live_stock(
        db,
        store_id=store.id,
        product_id=product.id,
        quantity=quantity,
    )
    if stock_err:
        return (
            truncate_utf8_text(stock_err),
            "checkout_insufficient_stock",
            {"action": "insufficient_stock"},
            None,
        )

    existing_meta = dict(customer.metadata_json or {})
    prefilled_name = (
        str(existing_meta["verified_buyer_name"]).strip()
        if isinstance(existing_meta.get("verified_buyer_name"), str)
        and existing_meta["verified_buyer_name"].strip()
        else None
    )
    prefilled_phone = customer.phone
    prefilled_address = (
        str(existing_meta["delivery_address"]).strip()
        if isinstance(existing_meta.get("delivery_address"), str)
        and existing_meta["delivery_address"].strip()
        else None
    )

    draft = InstagramCheckoutDraft(
        stage=(
            "awaiting_confirmation"
            if prefilled_name and prefilled_phone and prefilled_address
            else "collecting_details"
        ),
        checkout_token=uuid.uuid4(),
        product_id=product.id,
        product_name=product.name,
        quantity=quantity,
        unit_price=str(product.price),
        currency=product.currency,
        buyer_name=prefilled_name,
        phone=prefilled_phone,
        delivery_address=prefilled_address,
    )

    if draft.stage == "awaiting_confirmation":
        return (
            _format_final_summary_prompt(draft),
            "checkout_awaiting_confirmation",
            {"action": "awaiting_confirmation"},
            draft,
        )

    return (
        _format_missing_details_prompt(draft),
        "checkout_collecting_details",
        {"action": "collecting_details"},
        draft,
    )
