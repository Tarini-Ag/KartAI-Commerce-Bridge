"""Tests for Google Gemini Interactions API provider and provider selection."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections.abc import Generator
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from google.genai import errors as genai_errors
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.assistant import (
    DEFAULT_GEMINI_MODEL,
    DEFAULT_GEMINI_TIMEOUT_SECONDS,
    DEFAULT_SIMULATOR_GEMINI_TIMEOUT_SECONDS,
    AssistantConfigurationError,
    AssistantContext,
    AssistantProviderError,
    AssistantProviderRateLimitError,
    AssistantProviderTimeoutError,
    AssistantService,
    GeminiInteractionsProvider,
    GeminiSettings,
    OpenAIResponsesProvider,
    build_gemini_tools_for_role,
    create_assistant_provider,
    get_gemini_settings,
    get_selected_provider_name,
    get_simulator_gemini_settings,
    get_simulator_gemini_timeout_seconds,
    run_assistant_turn,
)
from app.db import get_engine
from app.models.customer import Customer
from app.models.inventory import Inventory
from app.models.order import Order
from app.models.order_item import OrderItem
from app.models.product import Product
from app.models.seller import Seller
from app.models.store import Store


class FakeStep(SimpleNamespace):
    """Minimal step mock supporting model_dump(exclude_none=True)."""

    def model_dump(self, exclude_none: bool = False) -> dict[str, Any]:
        data = dict(self.__dict__)
        if exclude_none:
            return {k: v for k, v in data.items() if v is not None}
        return data


def _make_text_interaction(
    text: str,
    interaction_id: str = "int_text_1",
    status: str = "completed",
) -> SimpleNamespace:
    return SimpleNamespace(
        id=interaction_id,
        status=status,
        output_text=text,
        steps=[
            FakeStep(
                type="model_output",
                content=[SimpleNamespace(type="text", text=text)],
            )
        ],
    )


def _make_function_call_interaction(
    calls: list[tuple[str, str, Any]],
    *,
    include_thought: bool = False,
    interaction_id: str = "int_fc_1",
) -> SimpleNamespace:
    steps: list[FakeStep] = []
    if include_thought:
        steps.append(
            FakeStep(
                type="thought",
                signature="sig_opaque_thought_123",
                summary="Checking catalog.",
            )
        )
    for call_id, name, arguments in calls:
        steps.append(
            FakeStep(
                type="function_call",
                id=call_id,
                name=name,
                arguments=arguments,
            )
        )
    return SimpleNamespace(
        id=interaction_id,
        status="requires_action",
        output_text=None,
        steps=steps,
    )


class FakeAsyncInteractions:
    """Fake client.aio.interactions resource capturing create calls."""

    def __init__(self, script: list[Any]) -> None:
        self._script = list(script)
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if not self._script:
            raise AssertionError("FakeAsyncInteractions script exhausted unexpectedly.")
        nxt = self._script.pop(0)
        if isinstance(nxt, BaseException):
            raise nxt
        return nxt


class FakeGeminiClient:
    """Drop-in replacement for google.genai.Client with async interactions."""

    def __init__(self, script: list[Any]) -> None:
        self.aio = SimpleNamespace(interactions=FakeAsyncInteractions(script))


@pytest.fixture(scope="module")
def db_session() -> Generator[Session, None, None]:
    engine = get_engine()
    with Session(bind=engine, expire_on_commit=False) as session:
        yield session


@pytest.fixture(scope="module")
def gemini_store() -> Generator[dict[str, uuid.UUID], None, None]:
    """Seed isolated store, product, inventory, customer, and order in Supabase PostgreSQL."""
    engine = get_engine()
    suffix = uuid.uuid4().hex[:10]

    with Session(bind=engine, expire_on_commit=False) as db:
        seller = Seller(
            name=f"Gemini Seller {suffix}",
            email=f"gem-seller-{suffix}@kartai.local",
            status="active",
        )
        db.add(seller)
        db.flush()

        store = Store(
            seller_id=seller.id,
            name=f"Gemini Store {suffix}",
            slug=f"gem-store-{suffix}",
            default_currency="INR",
            timezone="Asia/Kolkata",
        )
        db.add(store)
        db.flush()

        customer = Customer(
            store_id=store.id,
            name="Gemini Customer",
            phone=f"+919500{suffix[:6]}1",
        )
        db.add(customer)
        db.flush()

        product = Product(
            store_id=store.id,
            name="Terracotta Planter",
            description="Handcrafted matte planter",
            sku=f"GEM-POT-{suffix}",
            category="Homeware",
            price=Decimal("649.00"),
            currency="INR",
            is_active=True,
        )
        db.add(product)
        db.flush()

        inventory = Inventory(
            store_id=store.id,
            product_id=product.id,
            available_quantity=9,
            low_stock_threshold=3,
        )
        db.add(inventory)
        db.flush()

        ist = ZoneInfo("Asia/Kolkata")
        now_utc = datetime.now(timezone.utc).astimezone(ist).astimezone(timezone.utc)
        order = Order(
            store_id=store.id,
            customer_id=customer.id,
            order_number=f"GEM-ORD-{suffix}",
            status="confirmed",
            total_amount=Decimal("649.00"),
            currency="INR",
            placed_at=now_utc,
            items=[
                OrderItem(
                    store_id=store.id,
                    product_id=product.id,
                    product_name=product.name,
                    sku=product.sku,
                    unit_price=Decimal("649.00"),
                    quantity=1,
                    line_total=Decimal("649.00"),
                )
            ],
        )
        db.add(order)
        db.commit()

        ids = {
            "seller_id": seller.id,
            "store_id": store.id,
            "customer_id": customer.id,
            "product_id": product.id,
            "order_id": order.id,
        }

    try:
        yield ids
    finally:
        store_ids = [ids["store_id"]]
        with Session(bind=engine) as db:
            db.execute(delete(OrderItem).where(OrderItem.store_id.in_(store_ids)))
            db.execute(delete(Order).where(Order.store_id.in_(store_ids)))
            db.execute(delete(Inventory).where(Inventory.store_id.in_(store_ids)))
            db.execute(delete(Product).where(Product.store_id.in_(store_ids)))
            db.execute(delete(Customer).where(Customer.store_id.in_(store_ids)))
            db.execute(delete(Store).where(Store.id.in_(store_ids)))
            db.execute(delete(Seller).where(Seller.id == ids["seller_id"]))
            db.commit()


def test_gemini_configuration_and_provider_selection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("GEMINI_MODEL", "")
    with pytest.raises(AssistantConfigurationError):
        get_gemini_settings()

    monkeypatch.setenv("GEMINI_API_KEY", "AIza-test-secret-key-999")
    settings = get_gemini_settings()
    assert settings.model == DEFAULT_GEMINI_MODEL == "gemini-3.8-flash"
    assert "AIza-test-secret-key-999" not in repr(settings)
    assert "AIza-test-secret-key-999" not in str(settings)

    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.8-flash")
    monkeypatch.setenv("ASSISTANT_PROVIDER", "gemini")
    assert get_selected_provider_name() == "gemini"
    gem_provider = create_assistant_provider()
    assert isinstance(gem_provider, GeminiInteractionsProvider)
    assert gem_provider.provider_name == "gemini"
    assert gem_provider.model_name == "gemini-3.8-flash"

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-openai-999")
    monkeypatch.setenv("ASSISTANT_PROVIDER", "openai")
    assert get_selected_provider_name() == "openai"
    oai_provider = create_assistant_provider()
    assert isinstance(oai_provider, OpenAIResponsesProvider)
    assert oai_provider.provider_name == "openai"

    monkeypatch.setenv("ASSISTANT_PROVIDER", "invalid-provider")
    with pytest.raises(AssistantConfigurationError):
        get_selected_provider_name()


def test_simulator_gemini_settings_keep_global_timeout_and_bound_sdk_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-test-secret-key-999")
    monkeypatch.delenv("GEMINI_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("WHATSAPP_SIMULATOR_GEMINI_TIMEOUT_SECONDS", raising=False)

    global_settings = get_gemini_settings()
    sim_settings = get_simulator_gemini_settings()

    assert global_settings.timeout_seconds == DEFAULT_GEMINI_TIMEOUT_SECONDS == 30.0
    assert global_settings.fail_fast is False
    assert sim_settings.timeout_seconds == DEFAULT_SIMULATOR_GEMINI_TIMEOUT_SECONDS == 5.0
    assert sim_settings.fail_fast is True

    monkeypatch.setenv("WHATSAPP_SIMULATOR_GEMINI_TIMEOUT_SECONDS", "4.5")
    assert get_simulator_gemini_timeout_seconds() == 4.5
    custom_sim = get_simulator_gemini_settings()
    assert custom_sim.timeout_seconds == 4.5
    assert get_gemini_settings().timeout_seconds == 30.0

    provider = GeminiInteractionsProvider(settings=custom_sim)
    rc = provider._client.aio.interactions.sdk_configuration.retry_config
    assert provider._client.aio.interactions.sdk_configuration.timeout_ms == 4500
    assert rc.max_retries == 1
    assert rc.status_codes_override == ["599"]
    assert rc.backoff.initial_interval == 0
    assert rc.backoff.max_interval == 0


def test_gemini_tool_declarations_by_role() -> None:
    buyer_tools = build_gemini_tools_for_role("buyer")
    seller_tools = build_gemini_tools_for_role("seller")

    assert [t["name"] for t in buyer_tools] == [
        "search_products",
        "check_stock_availability",
        "track_order",
    ]
    assert [t["name"] for t in seller_tools] == [
        "get_todays_orders",
        "get_sales_summary",
        "get_low_stock_products",
    ]
    assert all(t["type"] == "function" for t in buyer_tools + seller_tools)


@pytest.mark.anyio
async def test_gemini_normal_text_and_factory_integration(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    gemini_store: dict[str, uuid.UUID],
) -> None:
    fake_client = FakeGeminiClient(
        [_make_text_interaction("Hello from KartAI Gemini demo assistant!")]
    )
    settings = GeminiSettings(api_key="AIza-dummy", model="gemini-3.8-flash")  # type: ignore[arg-type]
    provider = GeminiInteractionsProvider(settings=settings, client=fake_client)  # type: ignore[arg-type]

    monkeypatch.setenv("ASSISTANT_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-dummy")
    assert isinstance(create_assistant_provider(), GeminiInteractionsProvider)

    ctx = AssistantContext(
        store_id=gemini_store["store_id"],
        role="buyer",
        customer_id=gemini_store["customer_id"],
    )
    result = await AssistantService(provider=provider).run_turn(
        db=db_session,
        context=ctx,
        user_message="Hi there!",
    )

    assert result.provider == "gemini"
    assert result.model == "gemini-3.8-flash"
    assert result.message == "Hello from KartAI Gemini demo assistant!"
    assert result.iterations == 1
    assert len(fake_client.aio.interactions.calls) == 1
    sent = fake_client.aio.interactions.calls[0]
    assert sent["model"] == "gemini-3.8-flash"
    assert sent["store"] is False
    assert sent["input"] == [
        {"type": "user_input", "content": [{"type": "text", "text": "Hi there!"}]}
    ]


@pytest.mark.anyio
async def test_gemini_function_call_preserves_thought_steps_and_executes_sequential_tools(
    db_session: Session,
    gemini_store: dict[str, uuid.UUID],
) -> None:
    settings = GeminiSettings(api_key="AIza-dummy", model="gemini-3.8-flash")  # type: ignore[arg-type]

    # 1) Buyer function call with thought signature -> real Supabase product search -> final reply
    buyer_client = FakeGeminiClient(
        [
            _make_function_call_interaction(
                [("fc_1", "search_products", {"query": "Planter"})],
                include_thought=True,
            ),
            _make_text_interaction(
                "We carry the Terracotta Planter for INR 649.00 with 9 units in stock."
            ),
        ]
    )
    buyer_provider = GeminiInteractionsProvider(settings=settings, client=buyer_client)  # type: ignore[arg-type]
    buyer_ctx = AssistantContext(
        store_id=gemini_store["store_id"],
        role="buyer",
        customer_id=gemini_store["customer_id"],
    )
    buyer_result = await run_assistant_turn(
        db=db_session,
        context=buyer_ctx,
        user_message="Do you have any planters?",
        provider=buyer_provider,
    )
    assert buyer_result.iterations == 2
    assert buyer_result.tool_calls[0].tool_name == "search_products"
    assert buyer_result.tool_calls[0].status == "executed"

    turn2_steps = buyer_client.aio.interactions.calls[1]["input"]
    assert turn2_steps[1]["type"] == "thought"
    assert turn2_steps[1]["signature"] == "sig_opaque_thought_123"
    assert turn2_steps[2]["type"] == "function_call"
    assert turn2_steps[3]["type"] == "function_result"
    assert turn2_steps[3]["call_id"] == "fc_1"
    assert turn2_steps[3]["name"] == "search_products"
    decoded = json.loads(turn2_steps[3]["result"][0]["text"])
    assert decoded["ok"] is True
    assert decoded["result"]["items"][0]["name"] == "Terracotta Planter"

    # 2) Seller sequential tool calls: get_todays_orders -> get_sales_summary
    seller_client = FakeGeminiClient(
        [
            _make_function_call_interaction([("fc_s1", "get_todays_orders", {})]),
            _make_function_call_interaction([("fc_s2", "get_sales_summary", {})]),
            _make_text_interaction("You have 1 confirmed order today totaling INR 649.00."),
        ]
    )
    seller_provider = GeminiInteractionsProvider(settings=settings, client=seller_client)  # type: ignore[arg-type]
    seller_ctx = AssistantContext(store_id=gemini_store["store_id"], role="seller")
    seller_result = await run_assistant_turn(
        db=db_session,
        context=seller_ctx,
        user_message="Summarize today's orders and sales.",
        provider=seller_provider,
    )
    assert seller_result.iterations == 3
    assert [tc.tool_name for tc in seller_result.tool_calls] == [
        "get_todays_orders",
        "get_sales_summary",
    ]
    assert all(tc.status == "executed" for tc in seller_result.tool_calls)


@pytest.mark.anyio
async def test_gemini_invalid_arguments_and_unauthorized_tools(
    db_session: Session,
    gemini_store: dict[str, uuid.UUID],
) -> None:
    settings = GeminiSettings(api_key="AIza-dummy", model="gemini-3.8-flash")  # type: ignore[arg-type]
    buyer_ctx = AssistantContext(store_id=gemini_store["store_id"], role="buyer")

    # Unauthorized seller tool & invalid schema arguments are rejected and flagged is_error=True
    fake_client = FakeGeminiClient(
        [
            _make_function_call_interaction(
                [
                    ("fc_unauth", "get_sales_summary", {}),
                    (
                        "fc_bad_args",
                        "search_products",
                        {"min_price": "500.00", "max_price": "100.00"},
                    ),
                ]
            ),
            _make_text_interaction("I cannot access sales reports or use invalid price bounds."),
        ]
    )
    provider = GeminiInteractionsProvider(settings=settings, client=fake_client)  # type: ignore[arg-type]
    res = await run_assistant_turn(
        db=db_session,
        context=buyer_ctx,
        user_message="Show sales summary",
        provider=provider,
    )
    assert [tc.status for tc in res.tool_calls] == ["rejected", "rejected"]
    assert [tc.error_type for tc in res.tool_calls] == [
        "permission_denied",
        "invalid_arguments",
    ]
    turn2_steps = fake_client.aio.interactions.calls[1]["input"]
    result_steps = [s for s in turn2_steps if s.get("type") == "function_result"]
    assert all(s.get("is_error") is True for s in result_steps)

    # Malformed non-dict/non-str arguments from Gemini raise AssistantProviderError
    malformed_provider = GeminiInteractionsProvider(
        settings=settings,
        client=FakeGeminiClient(
            [_make_function_call_interaction([("fc_bad", "search_products", ["bad"])])]
        ),  # type: ignore[arg-type]
    )
    with pytest.raises(AssistantProviderError):
        await run_assistant_turn(
            db=db_session,
            context=buyer_ctx,
            user_message="Find products",
            provider=malformed_provider,
        )


@pytest.mark.anyio
async def test_gemini_provider_errors_and_timeouts(
    db_session: Session,
    gemini_store: dict[str, uuid.UUID],
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret_key = "AIzaTestSecretKeyDoNotLog12345"
    settings = GeminiSettings(api_key=secret_key, model="gemini-3.8-flash")  # type: ignore[arg-type]
    ctx = AssistantContext(store_id=gemini_store["store_id"], role="buyer")

    caplog.set_level(logging.ERROR, logger="app.assistant.providers.gemini_provider")

    # 1. Timeout preserves cause and logs structured metadata
    caplog.clear()
    timeout_err = asyncio.TimeoutError("socket wait timed out")
    timeout_provider = GeminiInteractionsProvider(
        settings=settings,
        client=FakeGeminiClient([timeout_err]),  # type: ignore[arg-type]
    )
    with pytest.raises(AssistantProviderTimeoutError) as timeout_exc:
        await run_assistant_turn(
            db=db_session,
            context=ctx,
            user_message="CustomerPhone9876543210 Hi",
            provider=timeout_provider,
        )
    assert timeout_exc.value.__cause__ is timeout_err
    assert len(caplog.records) == 1
    rec = caplog.records[0]
    assert rec.model == "gemini-3.8-flash"
    assert rec.http_status == 504
    assert rec.error_category == "timeout"
    assert secret_key not in rec.getMessage()
    assert "CustomerPhone9876543210" not in rec.getMessage()

    # 2. Rate limit (429) vs Quota exceeded (429)
    caplog.clear()
    rate_err = genai_errors.APIError(
        429,
        {"error": {"status": "RESOURCE_EXHAUSTED", "message": "Too many requests; rate limit hit."}},
    )
    rate_provider = GeminiInteractionsProvider(
        settings=settings,
        client=FakeGeminiClient([rate_err]),  # type: ignore[arg-type]
    )
    with pytest.raises(AssistantProviderRateLimitError) as rate_exc:
        await run_assistant_turn(db=db_session, context=ctx, user_message="Hi", provider=rate_provider)
    assert rate_exc.value.__cause__ is rate_err
    assert caplog.records[-1].http_status == 429
    assert caplog.records[-1].error_category == "rate_limit"

    caplog.clear()
    quota_err = genai_errors.APIError(
        429,
        {"error": {"status": "RESOURCE_EXHAUSTED", "message": "You exceeded your current quota."}},
    )
    quota_provider = GeminiInteractionsProvider(
        settings=settings,
        client=FakeGeminiClient([quota_err]),  # type: ignore[arg-type]
    )
    with pytest.raises(AssistantProviderRateLimitError) as quota_exc:
        await run_assistant_turn(db=db_session, context=ctx, user_message="Hi", provider=quota_provider)
    assert quota_exc.value.__cause__ is quota_err
    assert "quota" in str(quota_exc.value).lower()
    assert caplog.records[-1].http_status == 429
    assert caplog.records[-1].error_category == "quota_exceeded"

    # 3. Auth error (401) & secret scrubbing in provider error messages
    caplog.clear()
    auth_err = genai_errors.APIError(
        401,
        {
            "error": {
                "status": "UNAUTHENTICATED",
                "message": f"Invalid key ?key={secret_key} Bearer {secret_key}",
            }
        },
    )
    auth_provider = GeminiInteractionsProvider(
        settings=settings,
        client=FakeGeminiClient([auth_err]),  # type: ignore[arg-type]
    )
    with pytest.raises(AssistantConfigurationError) as auth_exc:
        await run_assistant_turn(db=db_session, context=ctx, user_message="Hi", provider=auth_provider)
    assert auth_exc.value.__cause__ is auth_err
    assert caplog.records[-1].http_status == 401
    assert caplog.records[-1].error_category == "authentication"
    assert secret_key not in caplog.records[-1].getMessage()
    assert "[REDACTED]" in caplog.records[-1].provider_message

    # 4. Model not found (404)
    caplog.clear()
    model_err = genai_errors.APIError(
        404,
        {"error": {"status": "NOT_FOUND", "message": "models/gemini-3.8-flash is not found"}},
    )
    model_provider = GeminiInteractionsProvider(
        settings=settings,
        client=FakeGeminiClient([model_err]),  # type: ignore[arg-type]
    )
    with pytest.raises(AssistantConfigurationError) as model_exc:
        await run_assistant_turn(db=db_session, context=ctx, user_message="Hi", provider=model_provider)
    assert model_exc.value.__cause__ is model_err
    assert "not found" in str(model_exc.value).lower()
    assert caplog.records[-1].http_status == 404
    assert caplog.records[-1].error_category == "model_not_found"

    # 5. Temporary service outage (503 Service Unavailable)
    caplog.clear()
    outage_err = genai_errors.APIError(
        503,
        {"error": {"status": "UNAVAILABLE", "message": "The model is overloaded. Service Unavailable."}},
    )
    outage_provider = GeminiInteractionsProvider(
        settings=settings,
        client=FakeGeminiClient([outage_err]),  # type: ignore[arg-type]
    )
    with pytest.raises(AssistantProviderError) as outage_exc:
        await run_assistant_turn(db=db_session, context=ctx, user_message="Hi", provider=outage_provider)
    assert outage_exc.value.__cause__ is outage_err
    assert "HTTP 503" in str(outage_exc.value)
    assert caplog.records[-1].http_status == 503
    assert caplog.records[-1].error_category == "service_unavailable"
    assert caplog.records[-1].model == "gemini-3.8-flash"
    assert "Service Unavailable" in caplog.records[-1].provider_message

    # 6. Network error & failed interaction status
    net_err = httpx.ConnectError("Network unreachable")
    net_provider = GeminiInteractionsProvider(
        settings=settings,
        client=FakeGeminiClient([net_err]),  # type: ignore[arg-type]
    )
    with pytest.raises(AssistantProviderError) as net_exc:
        await run_assistant_turn(db=db_session, context=ctx, user_message="Hi", provider=net_provider)
    assert net_exc.value.__cause__ is net_err

    failed_provider = GeminiInteractionsProvider(
        settings=settings,
        client=FakeGeminiClient([_make_text_interaction("", status="failed")]),  # type: ignore[arg-type]
    )
    with pytest.raises(AssistantProviderError):
        await run_assistant_turn(db=db_session, context=ctx, user_message="Hi", provider=failed_provider)


@pytest.mark.anyio
async def test_gemini_provider_enforces_asyncio_wall_clock_timeout(
    db_session: Session,
    gemini_store: dict[str, uuid.UUID],
    caplog: pytest.LogCaptureFixture,
) -> None:
    class HangingInteractions:
        async def create(self, **kwargs: Any) -> Any:
            await asyncio.sleep(2.0)
            return _make_text_interaction("too late")

    caplog.set_level(logging.ERROR, logger="app.assistant.providers.gemini_provider")
    caplog.clear()

    settings = GeminiSettings(
        api_key="AIza-timeout-secret",  # type: ignore[arg-type]
        model="gemini-3.8-flash",
        timeout_seconds=0.1,
        fail_fast=True,
    )
    hanging_client = SimpleNamespace(aio=SimpleNamespace(interactions=HangingInteractions()))
    provider = GeminiInteractionsProvider(settings=settings, client=hanging_client)  # type: ignore[arg-type]
    ctx = AssistantContext(store_id=gemini_store["store_id"], role="buyer")

    with pytest.raises(AssistantProviderTimeoutError) as exc_info:
        await run_assistant_turn(db=db_session, context=ctx, user_message="Hi", provider=provider)
    assert isinstance(exc_info.value.__cause__, (asyncio.TimeoutError, TimeoutError))
    assert caplog.records[-1].error_category == "timeout"
    assert caplog.records[-1].latency_ms is not None
    assert "AIza-timeout-secret" not in caplog.records[-1].getMessage()


@pytest.mark.anyio
async def test_gemini_provider_maps_gaos_compat_errors(
    db_session: Session,
    gemini_store: dict[str, uuid.UUID],
    caplog: pytest.LogCaptureFixture,
) -> None:
    from google.genai._gaos.lib import compat_errors as gaos_errors

    settings = GeminiSettings(
        api_key="AIza-gaos-secret",  # type: ignore[arg-type]
        model="gemini-3.8-flash",
    )
    ctx = AssistantContext(store_id=gemini_store["store_id"], role="seller")
    caplog.set_level(logging.ERROR, logger="app.assistant.providers.gemini_provider")

    req = httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/interactions")
    rate_resp = httpx.Response(429, request=req)
    gaos_rate_err = gaos_errors.RateLimitError(
        "Rate limit exceeded on Free Tier",
        response=rate_resp,
        body={
            "error": {
                "code": "too_many_requests",
                "message": "Rate limit exceeded for model gemini-3.8-flash (limit: 20 requests per day on Free Tier).",
            }
        },
    )
    caplog.clear()
    provider = GeminiInteractionsProvider(
        settings=settings,
        client=FakeGeminiClient([gaos_rate_err]),  # type: ignore[arg-type]
    )
    with pytest.raises(AssistantProviderRateLimitError) as rate_exc:
        await run_assistant_turn(db=db_session, context=ctx, user_message="Low stock?", provider=provider)
    assert rate_exc.value.__cause__ is gaos_rate_err
    assert caplog.records[-1].http_status == 429
    assert caplog.records[-1].error_category == "quota_exceeded"
    assert "AIza-gaos-secret" not in caplog.records[-1].getMessage()

    outage_resp = httpx.Response(503, request=req)
    gaos_503_err = gaos_errors.InternalServerError(
        "Service unavailable",
        response=outage_resp,
        body={"error": {"status": "UNAVAILABLE", "message": "Service unavailable."}},
    )
    caplog.clear()
    outage_provider = GeminiInteractionsProvider(
        settings=settings,
        client=FakeGeminiClient([gaos_503_err]),  # type: ignore[arg-type]
    )
    with pytest.raises(AssistantProviderError) as outage_exc:
        await run_assistant_turn(db=db_session, context=ctx, user_message="Low stock?", provider=outage_provider)
    assert outage_exc.value.__cause__ is gaos_503_err
    assert "HTTP 503" in str(outage_exc.value)
    assert caplog.records[-1].http_status == 503
    assert caplog.records[-1].error_category == "service_unavailable"

    caplog.clear()
    timeout_provider = GeminiInteractionsProvider(
        settings=settings,
        client=FakeGeminiClient([gaos_errors.APITimeoutError(request=req)]),  # type: ignore[arg-type]
    )
    with pytest.raises(AssistantProviderTimeoutError):
        await run_assistant_turn(db=db_session, context=ctx, user_message="Low stock?", provider=timeout_provider)
    assert caplog.records[-1].error_category == "timeout"
