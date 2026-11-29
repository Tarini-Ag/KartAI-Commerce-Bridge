"""Integration tests for POST /api/v1/assistant/seller/chat."""

from __future__ import annotations

import json
import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from google.genai import errors as genai_errors
from sqlalchemy import delete, func, select

from app.api.v1.assistant import get_assistant_provider_override
from app.assistant.config import GeminiSettings
from app.assistant.permissions import (
    AssistantConfigurationError,
    AssistantNotFoundError,
    AssistantPermissionError,
    AssistantProviderError,
    AssistantProviderRateLimitError,
    AssistantProviderTimeoutError,
    AssistantValidationError,
)
from app.assistant.providers.base import ProviderToolCall, ProviderTurnResult
from app.assistant.providers.gemini_provider import GeminiInteractionsProvider
from app.assistant.registry import ToolDefinition
from app.assistant.service import MAX_HISTORY_MESSAGES, SELLER_SYSTEM_INSTRUCTIONS
from app.db import SessionLocal
from app.main import app
from app.models.ai_action_log import AIActionLog
from app.models.customer import Customer
from app.models.inventory import Inventory
from app.models.order import Order
from app.models.order_item import OrderItem
from app.models.product import Product
from app.models.seller import Seller
from app.models.store import Store


class FakeSellerAssistantProvider:
    """Deterministic async AssistantProvider returning scripted turns or exceptions."""

    def __init__(self, script: list[ProviderTurnResult | Exception]) -> None:
        self._script = list(script)
        self.calls: list[dict[str, Any]] = []

    @property
    def provider_name(self) -> str:
        return "gemini"

    @property
    def model_name(self) -> str:
        return "mock-gemini-flash"

    async def generate_turn(
        self,
        *,
        instructions: str,
        input_items: list[dict[str, Any]],
        tools: list[ToolDefinition],
    ) -> ProviderTurnResult:
        self.calls.append(
            {
                "instructions": instructions,
                "input_items": list(input_items),
                "tool_names": [tool.name for tool in tools],
            }
        )
        if not self._script:
            raise AssertionError("FakeSellerAssistantProvider script exhausted.")
        next_item = self._script.pop(0)
        if isinstance(next_item, Exception):
            raise next_item
        return next_item


@pytest.fixture()
def seller_assistant_env(monkeypatch: pytest.MonkeyPatch):
    """Create isolated demo store, secondary store, product/inventory, and confirmed order."""
    suffix = uuid.uuid4().hex[:8]
    with SessionLocal() as db:
        seller = Seller(
            name=f"Assistant Seller {suffix}",
            email=f"assistant-seller-{suffix}@example.com",
            phone="+919800000201",
            status="active",
        )
        db.add(seller)
        db.flush()

        demo_store = Store(
            seller_id=seller.id,
            name=f"Assistant Demo {suffix}",
            slug=f"assistant-demo-{suffix}",
            default_currency="INR",
            timezone="Asia/Kolkata",
            is_active=True,
        )
        other_store = Store(
            seller_id=seller.id,
            name=f"Assistant Other {suffix}",
            slug=f"assistant-other-{suffix}",
            default_currency="INR",
            timezone="Asia/Kolkata",
            is_active=True,
        )
        db.add_all([demo_store, other_store])
        db.flush()

        low_stock_product = Product(
            store_id=demo_store.id,
            name=f"Handloom Kurta {suffix}",
            sku=f"AST-LOW-{suffix}",
            price=Decimal("850.00"),
            currency="INR",
            is_active=True,
        )
        healthy_product = Product(
            store_id=demo_store.id,
            name=f"Cotton Stole {suffix}",
            sku=f"AST-OK-{suffix}",
            price=Decimal("400.00"),
            currency="INR",
            is_active=True,
        )
        db.add_all([low_stock_product, healthy_product])
        db.flush()

        low_inv = Inventory(
            store_id=demo_store.id,
            product_id=low_stock_product.id,
            available_quantity=2,
            low_stock_threshold=5,
        )
        healthy_inv = Inventory(
            store_id=demo_store.id,
            product_id=healthy_product.id,
            available_quantity=20,
            low_stock_threshold=3,
        )
        customer = Customer(
            store_id=demo_store.id,
            name="Seller Chat Customer",
            phone="+919811199999",
        )
        db.add_all([low_inv, healthy_inv, customer])
        db.flush()

        order = Order(
            store_id=demo_store.id,
            customer_id=customer.id,
            order_number=f"AST-ORD-{suffix}",
            status="confirmed",
            total_amount=Decimal("850.00"),
            currency="INR",
        )
        db.add(order)
        db.flush()

        order_item = OrderItem(
            store_id=demo_store.id,
            order_id=order.id,
            product_id=low_stock_product.id,
            product_name=low_stock_product.name,
            sku=low_stock_product.sku,
            unit_price=Decimal("850.00"),
            quantity=1,
            line_total=Decimal("850.00"),
        )
        db.add(order_item)
        db.commit()

        fixture_data = {
            "seller_id": seller.id,
            "demo_store_id": demo_store.id,
            "other_store_id": other_store.id,
            "low_stock_sku": low_stock_product.sku,
            "order_number": order.order_number,
        }

    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("ENABLE_DEMO_STORE", "true")
    monkeypatch.setenv("DEMO_STORE_ID", str(fixture_data["demo_store_id"]))

    def install_provider(provider: FakeSellerAssistantProvider):
        app.dependency_overrides[get_assistant_provider_override] = lambda: provider
        return provider

    try:
        with TestClient(app) as client:
            yield client, fixture_data, install_provider
    finally:
        app.dependency_overrides.pop(get_assistant_provider_override, None)
        with SessionLocal() as cleanup_db:
            store_ids = [fixture_data["demo_store_id"], fixture_data["other_store_id"]]
            cleanup_db.execute(
                delete(AIActionLog).where(AIActionLog.store_id.in_(store_ids))
            )
            order_ids = list(
                cleanup_db.scalars(select(Order.id).where(Order.store_id.in_(store_ids)))
            )
            if order_ids:
                cleanup_db.execute(
                    delete(OrderItem).where(OrderItem.order_id.in_(order_ids))
                )
            cleanup_db.execute(delete(Order).where(Order.store_id.in_(store_ids)))
            cleanup_db.execute(
                delete(Inventory).where(Inventory.store_id.in_(store_ids))
            )
            cleanup_db.execute(delete(Product).where(Product.store_id.in_(store_ids)))
            cleanup_db.execute(delete(Customer).where(Customer.store_id.in_(store_ids)))
            cleanup_db.execute(delete(Store).where(Store.id.in_(store_ids)))
            cleanup_db.execute(
                delete(Seller).where(Seller.id == fixture_data["seller_id"])
            )
            cleanup_db.commit()


def test_seller_chat_success_with_mocked_provider(seller_assistant_env):
    client, ids, install_provider = seller_assistant_env
    provider = install_provider(
        FakeSellerAssistantProvider(
            [
                ProviderTurnResult(
                    response_id="resp_1",
                    output_text="You have 1 confirmed order today totaling ₹850.00.",
                )
            ]
        )
    )

    resp = client.post(
        "/api/v1/assistant/seller/chat",
        json={
            "store_id": str(ids["demo_store_id"]),
            "message": "Give me a quick store overview.",
        },
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["role"] == "seller"
    assert body["store_id"] == str(ids["demo_store_id"])
    assert body["provider"] == "gemini"
    assert body["model"] == "mock-gemini-flash"
    assert body["message"] == "You have 1 confirmed order today totaling ₹850.00."
    assert body["iterations"] == 1
    assert body["tool_calls"] == []

    assert len(provider.calls) == 1
    assert provider.calls[0]["instructions"] == SELLER_SYSTEM_INSTRUCTIONS
    assert sorted(provider.calls[0]["tool_names"]) == [
        "get_low_stock_products",
        "get_sales_summary",
        "get_todays_orders",
    ]

    with SessionLocal() as db:
        log = db.scalar(
            select(AIActionLog).where(AIActionLog.store_id == ids["demo_store_id"])
        )
        assert log is not None
        assert log.action_type == "seller_assistant_chat"
        assert log.execution_status == "succeeded"


def test_seller_chat_executes_permitted_seller_tool_and_blocks_buyer_tool(
    seller_assistant_env,
):
    client, ids, install_provider = seller_assistant_env
    provider = install_provider(
        FakeSellerAssistantProvider(
            [
                ProviderTurnResult(
                    response_id="resp_tool_1",
                    output_text=None,
                    tool_calls=[
                        ProviderToolCall(
                            call_id="call_low_1",
                            name="get_low_stock_products",
                            arguments_json="{}",
                        ),
                        ProviderToolCall(
                            call_id="call_denied_1",
                            name="track_order",
                            arguments_json=json.dumps(
                                {"order_number": ids["order_number"]}
                            ),
                        ),
                    ],
                ),
                ProviderTurnResult(
                    response_id="resp_tool_2",
                    output_text="1 product is low on stock: Handloom Kurta (2 left).",
                ),
            ]
        )
    )

    resp = client.post(
        "/api/v1/assistant/seller/chat",
        json={
            "store_id": str(ids["demo_store_id"]),
            "message": "Which products are running low on stock?",
        },
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["iterations"] == 2
    assert body["message"] == "1 product is low on stock: Handloom Kurta (2 left)."
    assert body["tool_calls"] == [
        {
            "call_id": "call_low_1",
            "tool_name": "get_low_stock_products",
            "status": "executed",
            "error_type": None,
        },
        {
            "call_id": "call_denied_1",
            "tool_name": "track_order",
            "status": "rejected",
            "error_type": "permission_denied",
        },
    ]

    second_turn_items = provider.calls[1]["input_items"]
    outputs = [
        item for item in second_turn_items if item.get("type") == "function_call_output"
    ]
    assert len(outputs) == 2
    low_payload = json.loads(outputs[0]["output"])
    assert low_payload["ok"] is True
    assert low_payload["result"]["total"] == 1
    assert low_payload["result"]["items"][0]["sku"] == ids["low_stock_sku"]
    assert low_payload["result"]["items"][0]["available_quantity"] == 2

    denied_payload = json.loads(outputs[1]["output"])
    assert denied_payload["ok"] is False
    assert denied_payload["error"] == "permission_denied"


def test_seller_chat_rejects_mismatched_store_id(seller_assistant_env):
    client, ids, install_provider = seller_assistant_env
    provider = install_provider(FakeSellerAssistantProvider([]))

    resp = client.post(
        "/api/v1/assistant/seller/chat",
        json={
            "store_id": str(ids["other_store_id"]),
            "message": "Show today's orders.",
        },
    )

    assert resp.status_code == 403
    assert "configured demo store" in resp.json()["detail"]
    assert len(provider.calls) == 0


def test_seller_chat_rejects_when_demo_mode_disabled(
    seller_assistant_env,
    monkeypatch: pytest.MonkeyPatch,
):
    client, ids, install_provider = seller_assistant_env
    provider = install_provider(FakeSellerAssistantProvider([]))

    monkeypatch.setenv("ENABLE_DEMO_STORE", "false")
    resp = client.post(
        "/api/v1/assistant/seller/chat",
        json={
            "store_id": str(ids["demo_store_id"]),
            "message": "Show today's orders.",
        },
    )
    assert resp.status_code == 404
    assert len(provider.calls) == 0


def test_seller_chat_rejects_in_production_mode(
    seller_assistant_env,
    monkeypatch: pytest.MonkeyPatch,
):
    client, ids, install_provider = seller_assistant_env
    provider = install_provider(FakeSellerAssistantProvider([]))

    monkeypatch.setenv("APP_ENV", "production")
    resp = client.post(
        "/api/v1/assistant/seller/chat",
        json={
            "store_id": str(ids["demo_store_id"]),
            "message": "Show sales summary.",
        },
    )
    assert resp.status_code == 404
    assert len(provider.calls) == 0


@pytest.mark.parametrize(
    "override_payload",
    [
        {"role": "buyer"},
        {"customer_id": str(uuid.uuid4())},
        {"role": "buyer", "customer_id": str(uuid.uuid4())},
        {"message": "   "},
    ],
)
def test_seller_chat_rejects_client_role_customer_override_and_blank_message(
    seller_assistant_env,
    override_payload: dict[str, Any],
):
    client, ids, install_provider = seller_assistant_env
    provider = install_provider(FakeSellerAssistantProvider([]))

    payload: dict[str, Any] = {
        "store_id": str(ids["demo_store_id"]),
        "message": "Check sales summary.",
    }
    payload.update(override_payload)

    resp = client.post("/api/v1/assistant/seller/chat", json=payload)
    assert resp.status_code == 422
    assert len(provider.calls) == 0


@pytest.mark.parametrize(
    ("exc", "expected_status"),
    [
        (AssistantValidationError("Invalid request parameter."), 422),
        (AssistantNotFoundError("Store not found."), 404),
        (AssistantPermissionError("Forbidden tool access."), 403),
        (AssistantConfigurationError("secret-api-key-value-do-not-leak"), 503),
        (AssistantProviderRateLimitError("Rate limited"), 429),
        (AssistantProviderTimeoutError("Timed out"), 504),
        (AssistantProviderError("Upstream error"), 502),
    ],
)
def test_seller_chat_maps_provider_and_domain_errors_to_http_statuses(
    seller_assistant_env,
    exc: Exception,
    expected_status: int,
):
    client, ids, install_provider = seller_assistant_env
    install_provider(FakeSellerAssistantProvider([exc]))

    resp = client.post(
        "/api/v1/assistant/seller/chat",
        json={
            "store_id": str(ids["demo_store_id"]),
            "message": "Summarize seasonal merchandising trends.",
        },
    )

    assert resp.status_code == expected_status
    detail = resp.json()["detail"]
    assert "secret-api-key-value-do-not-leak" not in detail

    with SessionLocal() as db:
        failed_count = db.scalar(
            select(func.count(AIActionLog.id)).where(
                AIActionLog.store_id == ids["demo_store_id"],
                AIActionLog.execution_status == "failed",
                AIActionLog.error_code == type(exc).__name__,
            )
        )
        assert failed_count == 1


def test_seller_chat_maps_max_iterations_exceeded_to_502(seller_assistant_env):
    client, ids, install_provider = seller_assistant_env
    infinite_tool_turns = [
        ProviderTurnResult(
            response_id=f"loop_{i}",
            output_text=None,
            tool_calls=[
                ProviderToolCall(
                    call_id=f"call_{i}",
                    name="get_low_stock_products",
                    arguments_json="{}",
                )
            ],
        )
        for i in range(6)
    ]
    install_provider(FakeSellerAssistantProvider(infinite_tool_turns))

    resp = client.post(
        "/api/v1/assistant/seller/chat",
        json={
            "store_id": str(ids["demo_store_id"]),
            "message": "Keep checking low stock forever.",
        },
    )

    assert resp.status_code == 502


def test_seller_chat_bounds_conversation_history(seller_assistant_env):
    client, ids, install_provider = seller_assistant_env
    provider = install_provider(
        FakeSellerAssistantProvider(
            [
                ProviderTurnResult(
                    response_id="resp_hist",
                    output_text="History bounded cleanly.",
                )
            ]
        )
    )

    history = [
        {
            "role": "user" if idx % 2 == 0 else "assistant",
            "content": f"msg-{idx}",
        }
        for idx in range(25)
    ]

    resp = client.post(
        "/api/v1/assistant/seller/chat",
        json={
            "store_id": str(ids["demo_store_id"]),
            "message": "Latest question",
            "history": history,
        },
    )

    assert resp.status_code == 200
    forwarded_items = provider.calls[0]["input_items"]
    assert len(forwarded_items) == MAX_HISTORY_MESSAGES + 1
    assert forwarded_items[0]["content"] == "msg-5"
    assert forwarded_items[-2]["content"] == "msg-24"
    assert forwarded_items[-1] == {"role": "user", "content": "Latest question"}

    too_long_history = [{"role": "user", "content": f"m-{i}"} for i in range(101)]
    too_long_resp = client.post(
        "/api/v1/assistant/seller/chat",
        json={
            "store_id": str(ids["demo_store_id"]),
            "message": "Overflow check",
            "history": too_long_history,
        },
    )
    assert too_long_resp.status_code == 422


def test_seller_chat_surfaces_classified_gemini_outage_and_config_details(
    seller_assistant_env,
):
    client, ids, _ = seller_assistant_env

    class _RaisingInteractions:
        def __init__(self, exc: Exception) -> None:
            self._exc = exc

        async def create(self, **kwargs: Any) -> Any:
            raise self._exc

    def install_gemini_error(exc: Exception, model: str = "gemini-3.8-flash") -> None:
        settings = GeminiSettings(api_key="AIza-fake-route-secret", model=model)  # type: ignore[arg-type]
        fake_client = SimpleNamespace(aio=SimpleNamespace(interactions=_RaisingInteractions(exc)))
        provider = GeminiInteractionsProvider(settings=settings, client=fake_client)  # type: ignore[arg-type]
        app.dependency_overrides[get_assistant_provider_override] = lambda: provider

    # Gemini HTTP 503 Service Unavailable on unsupported query -> HTTP 502 with clear temporary-outage detail
    install_gemini_error(
        genai_errors.APIError(
            503,
            {"error": {"status": "UNAVAILABLE", "message": "Service temporarily unavailable"}},
        )
    )
    resp_503 = client.post(
        "/api/v1/assistant/seller/chat",
        json={
            "store_id": str(ids["demo_store_id"]),
            "message": "Write a seasonal promotional slogan.",
        },
    )
    assert resp_503.status_code == 502
    assert "temporarily unavailable" in resp_503.json()["detail"].lower()
    assert "AIza-fake-route-secret" not in resp_503.text

    # Gemini HTTP 404 Model Not Found -> HTTP 503 even on supported seller query (config error never falls back)
    install_gemini_error(
        genai_errors.APIError(
            404,
            {"error": {"status": "NOT_FOUND", "message": "Model not found"}},
        ),
        model="gemini-missing",
    )
    resp_404 = client.post(
        "/api/v1/assistant/seller/chat",
        json={
            "store_id": str(ids["demo_store_id"]),
            "message": "How many orders today?",
        },
    )
    assert resp_404.status_code == 503
    assert "gemini-missing" in resp_404.json()["detail"]

    # Gemini HTTP 429 Quota Exceeded on unsupported query -> HTTP 429 with quota detail
    install_gemini_error(
        genai_errors.APIError(
            429,
            {"error": {"status": "RESOURCE_EXHAUSTED", "message": "Quota exceeded"}},
        )
    )
    resp_429 = client.post(
        "/api/v1/assistant/seller/chat",
        json={
            "store_id": str(ids["demo_store_id"]),
            "message": "Write a seasonal promotional slogan.",
        },
    )
    assert resp_429.status_code == 429
    assert "quota" in resp_429.json()["detail"].lower()


def test_seller_chat_deterministic_fallback_for_all_three_questions_on_quota_and_timeout(
    seller_assistant_env,
):
    from google.genai._gaos.lib import compat_errors as gaos_errors

    client, ids, install_provider = seller_assistant_env

    # Add a pending order and a cancelled order in the demo store plus another store's order
    # to confirm real DB filtering and strict store isolation.
    with SessionLocal() as db:
        other_customer = Customer(
            store_id=ids["other_store_id"],
            name="Other Store Customer",
            phone="+919822200000",
        )
        other_product = Product(
            store_id=ids["other_store_id"],
            name="Secret Other Store Product",
            sku="OTHER-SECRET-001",
            price=Decimal("9999.00"),
            currency="INR",
            is_active=True,
        )
        db.add_all([other_customer, other_product])
        db.flush()

        db.add(
            Inventory(
                store_id=ids["other_store_id"],
                product_id=other_product.id,
                available_quantity=1,
                low_stock_threshold=5,
            )
        )
        db.add(
            Order(
                store_id=ids["other_store_id"],
                customer_id=other_customer.id,
                order_number="OTHER-SECRET-ORD",
                status="confirmed",
                total_amount=Decimal("9999.00"),
                currency="INR",
            )
        )
        demo_customer = db.scalar(
            select(Customer).where(Customer.store_id == ids["demo_store_id"])
        )
        assert demo_customer is not None
        db.add_all(
            [
                Order(
                    store_id=ids["demo_store_id"],
                    customer_id=demo_customer.id,
                    order_number="AST-PEND-EXTRA",
                    status="pending",
                    total_amount=Decimal("400.00"),
                    currency="INR",
                ),
                Order(
                    store_id=ids["demo_store_id"],
                    customer_id=demo_customer.id,
                    order_number="AST-CANC-EXTRA",
                    status="cancelled",
                    total_amount=Decimal("500.00"),
                    currency="INR",
                ),
            ]
        )
        db.commit()

    class _RaisingInteractions:
        def __init__(self, exc: Exception) -> None:
            self._exc = exc

        async def create(self, **kwargs: Any) -> Any:
            raise self._exc

    def install_gaos_rate_limit() -> None:
        import httpx

        req = httpx.Request(
            "POST", "https://generativelanguage.googleapis.com/v1beta/interactions"
        )
        exc = gaos_errors.RateLimitError(
            "Rate limit exceeded",
            response=httpx.Response(429, request=req),
            body={
                "error": {
                    "code": "too_many_requests",
                    "message": "Rate limit exceeded for model gemini-3.8-flash (limit: 20 requests per day on Free Tier).",
                }
            },
        )
        settings = GeminiSettings(
            api_key="AIza-fallback-secret", model="gemini-3.8-flash"  # type: ignore[arg-type]
        )
        fake_client = SimpleNamespace(
            aio=SimpleNamespace(interactions=_RaisingInteractions(exc))
        )
        provider = GeminiInteractionsProvider(settings=settings, client=fake_client)  # type: ignore[arg-type]
        app.dependency_overrides[get_assistant_provider_override] = lambda: provider

    # 1. Orders received today under real Gemini 429 quota failure
    install_gaos_rate_limit()
    orders_resp = client.post(
        "/api/v1/assistant/seller/chat",
        json={
            "store_id": str(ids["demo_store_id"]),
            "message": "How many orders did I receive today?",
        },
    )
    assert orders_resp.status_code == 200
    orders_body = orders_resp.json()
    assert orders_body["assistant_mode"] == "tool_fallback"
    assert orders_body["provider"] == "database_fallback"
    assert orders_body["model"] == "deterministic-seller-tools"
    assert orders_body["fallback_reason"] == "rate_limit"
    assert "gemini" not in orders_body["provider"].lower()
    assert "Database-backed fallback" in orders_body["message"]
    assert "3 order(s)" in orders_body["message"]
    assert ids["order_number"] in orders_body["message"]
    assert "OTHER-SECRET-ORD" not in orders_body["message"]
    assert [tc["tool_name"] for tc in orders_body["tool_calls"]] == ["get_todays_orders"]

    # 2. Today's sales summary under Gemini timeout failure
    install_provider(
        FakeSellerAssistantProvider(
            [AssistantProviderTimeoutError("Gemini timed out.")]
        )
    )
    sales_resp = client.post(
        "/api/v1/assistant/seller/chat",
        json={
            "store_id": str(ids["demo_store_id"]),
            "message": "Give me today's sales summary.",
        },
    )
    assert sales_resp.status_code == 200
    sales_body = sales_resp.json()
    assert sales_body["assistant_mode"] == "tool_fallback"
    assert sales_body["provider"] == "database_fallback"
    assert sales_body["fallback_reason"] == "timeout"
    assert "Database-backed fallback" in sales_body["message"]
    assert "850.00" in sales_body["message"]
    assert "1 pending" in sales_body["message"]
    assert "1 cancelled/refunded" in sales_body["message"]
    assert "9,999.00" not in sales_body["message"]
    assert [tc["tool_name"] for tc in sales_body["tool_calls"]] == ["get_sales_summary"]

    # 3. Low-stock products under temporary provider outage (503)
    install_provider(
        FakeSellerAssistantProvider(
            [AssistantProviderError("Gemini service is temporarily unavailable (HTTP 503).")]
        )
    )
    stock_resp = client.post(
        "/api/v1/assistant/seller/chat",
        json={
            "store_id": str(ids["demo_store_id"]),
            "message": "Which products are low on stock?",
        },
    )
    assert stock_resp.status_code == 200
    stock_body = stock_resp.json()
    assert stock_body["assistant_mode"] == "tool_fallback"
    assert stock_body["provider"] == "database_fallback"
    assert stock_body["fallback_reason"] == "provider_unavailable"
    assert "Database-backed fallback" in stock_body["message"]
    assert ids["low_stock_sku"] in stock_body["message"]
    assert "2 left" in stock_body["message"]
    assert "OTHER-SECRET-001" not in stock_body["message"]
    assert [tc["tool_name"] for tc in stock_body["tool_calls"]] == ["get_low_stock_products"]

    # 4. Store isolation still blocks other_store_id even during provider failure
    iso_resp = client.post(
        "/api/v1/assistant/seller/chat",
        json={
            "store_id": str(ids["other_store_id"]),
            "message": "Which products are low on stock?",
        },
    )
    assert iso_resp.status_code == 403


def test_seller_fallback_blocks_buyer_context_and_distinguishes_fallback_errors(
    seller_assistant_env,
):
    from app.assistant.schemas import AssistantContext
    from app.assistant.seller_fallback import run_seller_deterministic_fallback

    client, ids, install_provider = seller_assistant_env

    # Buyer context can never invoke seller deterministic fallback
    with SessionLocal() as db:
        with pytest.raises(AssistantPermissionError):
            run_seller_deterministic_fallback(
                db=db,
                context=AssistantContext(
                    store_id=ids["demo_store_id"],
                    role="buyer",
                    customer_id=uuid.uuid4(),
                ),
                message="Give me today's sales summary.",
                provider_error=AssistantProviderRateLimitError("Rate limited"),
            )

        # Simulate invalid store timezone so fallback itself fails cleanly after provider error
        store = db.scalar(select(Store).where(Store.id == ids["demo_store_id"]))
        assert store is not None
        store.timezone = "Invalid/Timezone"
        db.commit()

    install_provider(
        FakeSellerAssistantProvider(
            [AssistantProviderRateLimitError("Gemini API quota exceeded.")]
        )
    )
    resp = client.post(
        "/api/v1/assistant/seller/chat",
        json={
            "store_id": str(ids["demo_store_id"]),
            "message": "How many orders did I receive today?",
        },
    )
    assert resp.status_code == 422
    assert "database-backed fallback" in resp.json()["detail"].lower()

    with SessionLocal() as db:
        failed_log = db.scalar(
            select(AIActionLog)
            .where(
                AIActionLog.store_id == ids["demo_store_id"],
                AIActionLog.execution_status == "failed",
            )
            .order_by(AIActionLog.created_at.desc())
        )
        assert failed_log is not None
        assert failed_log.error_code is not None
        assert failed_log.error_code.startswith("fallback:")
        assert "provider_error=AssistantProviderRateLimitError" in (
            failed_log.result_summary or ""
        )
