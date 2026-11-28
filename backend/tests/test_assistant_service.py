"""Tests for Step 6B OpenAI Responses API integration and assistant orchestration."""

from __future__ import annotations

import json
import uuid
from collections.abc import Generator
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import httpx2
import pytest
from openai import APIConnectionError, APITimeoutError, AuthenticationError, RateLimitError
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.assistant import (
    BUYER_SYSTEM_INSTRUCTIONS,
    DEFAULT_OPENAI_MODEL,
    SELLER_SYSTEM_INSTRUCTIONS,
    AssistantConfigurationError,
    AssistantContext,
    AssistantMaxIterationsError,
    AssistantProviderError,
    AssistantProviderRateLimitError,
    AssistantProviderTimeoutError,
    AssistantService,
    AssistantValidationError,
    ConversationMessage,
    OpenAIResponsesProvider,
    OpenAISettings,
    build_openai_function_tool,
    build_openai_tools_for_role,
    get_openai_settings,
    get_system_instructions,
    get_tool_definition,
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


def _make_text_response(text: str, response_id: str = "resp_text_1") -> SimpleNamespace:
    return SimpleNamespace(
        id=response_id,
        status="completed",
        output_text=text,
        output=[
            SimpleNamespace(
                type="message",
                content=[SimpleNamespace(type="output_text", text=text)],
            )
        ],
    )


def _make_function_call_response(
    calls: list[tuple[str, str, str]],
    response_id: str = "resp_fc_1",
) -> SimpleNamespace:
    return SimpleNamespace(
        id=response_id,
        status="completed",
        output_text="",
        output=[
            SimpleNamespace(
                type="function_call",
                call_id=call_id,
                name=name,
                arguments=arguments_json,
            )
            for call_id, name, arguments_json in calls
        ],
    )


class FakeAsyncResponses:
    """Fake AsyncOpenAI.responses resource capturing requests and returning queued outputs."""

    def __init__(self, script: list[Any]) -> None:
        self._script = list(script)
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if not self._script:
            raise AssertionError("FakeAsyncResponses script exhausted unexpectedly.")
        nxt = self._script.pop(0)
        if isinstance(nxt, BaseException):
            raise nxt
        return nxt


class FakeAsyncOpenAI:
    """Drop-in replacement for AsyncOpenAI with a scripted responses endpoint."""

    def __init__(self, script: list[Any]) -> None:
        self.responses = FakeAsyncResponses(script)


@pytest.fixture(scope="module")
def db_session() -> Generator[Session, None, None]:
    engine = get_engine()
    with Session(bind=engine, expire_on_commit=False) as session:
        yield session


@pytest.fixture(scope="module")
def seeded_store() -> Generator[dict[str, uuid.UUID], None, None]:
    """Seed isolated store, products, inventory, customer, and order in Supabase PostgreSQL."""
    engine = get_engine()
    suffix = uuid.uuid4().hex[:10]

    with Session(bind=engine, expire_on_commit=False) as db:
        seller = Seller(
            name=f"LLM Seller {suffix}",
            email=f"llm-seller-{suffix}@kartai.local",
            status="active",
        )
        db.add(seller)
        db.flush()

        store = Store(
            seller_id=seller.id,
            name=f"LLM Store {suffix}",
            slug=f"llm-store-{suffix}",
            default_currency="INR",
            timezone="Asia/Kolkata",
        )
        db.add(store)
        db.flush()

        customer = Customer(
            store_id=store.id,
            name="LLM Customer",
            phone=f"+919600{suffix[:6]}1",
        )
        db.add(customer)
        db.flush()

        product = Product(
            store_id=store.id,
            name="Bamboo Tea Infuser",
            description="Eco-friendly loose-leaf infuser",
            sku=f"LLM-TEA-{suffix}",
            category="Kitchen",
            price=Decimal("799.00"),
            currency="INR",
            is_active=True,
        )
        db.add(product)
        db.flush()

        inventory = Inventory(
            store_id=store.id,
            product_id=product.id,
            available_quantity=12,
            low_stock_threshold=5,
        )
        db.add(inventory)
        db.flush()

        ist = ZoneInfo("Asia/Kolkata")
        now_ist = datetime.now(timezone.utc).astimezone(ist)
        placed_utc = now_ist.astimezone(timezone.utc)

        order = Order(
            store_id=store.id,
            customer_id=customer.id,
            order_number=f"LLM-ORD-{suffix}",
            status="paid",
            total_amount=Decimal("799.00"),
            currency="INR",
            placed_at=placed_utc,
            items=[
                OrderItem(
                    store_id=store.id,
                    product_id=product.id,
                    product_name=product.name,
                    sku=product.sku,
                    unit_price=Decimal("799.00"),
                    quantity=1,
                    line_total=Decimal("799.00"),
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


def test_provider_configuration_and_missing_api_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    with pytest.raises(AssistantConfigurationError):
        get_openai_settings()

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-secret-value-123")
    settings = get_openai_settings()
    assert settings.model == DEFAULT_OPENAI_MODEL == "gpt-6-luna"
    assert "sk-test-secret-value-123" not in repr(settings)
    assert "sk-test-secret-value-123" not in str(settings)

    monkeypatch.setenv("OPENAI_MODEL", "gpt-6-luna")
    monkeypatch.setenv("OPENAI_TIMEOUT_SECONDS", "15")
    custom_settings = get_openai_settings()
    assert custom_settings.timeout_seconds == 15.0


def test_tool_schema_conversion_and_role_filtering() -> None:
    buyer_tools = build_openai_tools_for_role("buyer")
    seller_tools = build_openai_tools_for_role("seller")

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

    check_stock_schema = build_openai_function_tool(
        get_tool_definition("check_stock_availability")
    )
    assert check_stock_schema["type"] == "function"
    assert check_stock_schema["strict"] is True
    assert check_stock_schema["parameters"]["additionalProperties"] is False

    search_schema = build_openai_function_tool(get_tool_definition("search_products"))
    assert search_schema["parameters"]["additionalProperties"] is False
    assert "store_id" not in search_schema["parameters"]["properties"]
    assert "role" not in search_schema["parameters"]["properties"]

    assert "demo assistant" in BUYER_SYSTEM_INSTRUCTIONS.lower()
    assert "demo assistant" in SELLER_SYSTEM_INSTRUCTIONS.lower()
    assert "confirmed, paid, fulfilled" in get_system_instructions("seller")


@pytest.mark.anyio
async def test_successful_normal_text_response(
    db_session: Session,
    seeded_store: dict[str, uuid.UUID],
) -> None:
    fake_client = FakeAsyncOpenAI(
        [_make_text_response("Hello! I can help you browse products or track your order.")]
    )
    settings = OpenAISettings(api_key="sk-test-dummy", model="gpt-6-luna")  # type: ignore[arg-type]
    provider = OpenAIResponsesProvider(settings=settings, client=fake_client)  # type: ignore[arg-type]

    ctx = AssistantContext(
        store_id=seeded_store["store_id"],
        role="buyer",
        customer_id=seeded_store["customer_id"],
    )
    result = await run_assistant_turn(
        db=db_session,
        context=ctx,
        user_message="Hi, what can you help me with?",
        history=[ConversationMessage(role="user", content="Previous question")],
        provider=provider,
    )

    assert result.message == "Hello! I can help you browse products or track your order."
    assert result.provider == "openai"
    assert result.model == "gpt-6-luna"
    assert result.iterations == 1
    assert result.tool_calls == []
    assert len(fake_client.responses.calls) == 1
    sent_call = fake_client.responses.calls[0]
    assert sent_call["model"] == "gpt-6-luna"
    assert [t["name"] for t in sent_call["tools"]] == [
        "search_products",
        "check_stock_availability",
        "track_order",
    ]
    assert sent_call["input"][0] == {"role": "user", "content": "Previous question"}
    assert sent_call["input"][1] == {
        "role": "user",
        "content": "Hi, what can you help me with?",
    }


@pytest.mark.anyio
async def test_function_call_execution_and_sequential_tool_calls(
    db_session: Session,
    seeded_store: dict[str, uuid.UUID],
) -> None:
    # 1) Buyer single tool call -> real Supabase product search
    buyer_client = FakeAsyncOpenAI(
        [
            _make_function_call_response(
                [("call_1", "search_products", '{"query": "Bamboo"}')]
            ),
            _make_text_response(
                "We have the Bamboo Tea Infuser priced at INR 799.00 with 12 in stock."
            ),
        ]
    )
    settings = OpenAISettings(api_key="sk-test-dummy", model="gpt-6-luna")  # type: ignore[arg-type]
    buyer_provider = OpenAIResponsesProvider(settings=settings, client=buyer_client)  # type: ignore[arg-type]

    buyer_ctx = AssistantContext(
        store_id=seeded_store["store_id"],
        role="buyer",
        customer_id=seeded_store["customer_id"],
    )
    buyer_result = await run_assistant_turn(
        db=db_session,
        context=buyer_ctx,
        user_message="Do you sell any bamboo tea items?",
        provider=buyer_provider,
    )
    assert buyer_result.iterations == 2
    assert len(buyer_result.tool_calls) == 1
    assert buyer_result.tool_calls[0].tool_name == "search_products"
    assert buyer_result.tool_calls[0].status == "executed"

    second_call_input = buyer_client.responses.calls[1]["input"]
    tool_output_item = second_call_input[-1]
    assert tool_output_item["type"] == "function_call_output"
    decoded = json.loads(tool_output_item["output"])
    assert decoded["ok"] is True
    assert decoded["result"]["items"][0]["name"] == "Bamboo Tea Infuser"
    assert decoded["result"]["items"][0]["available_quantity"] == 12

    # 2) Seller multiple sequential tool calls -> get_todays_orders then get_sales_summary
    seller_client = FakeAsyncOpenAI(
        [
            _make_function_call_response([("call_s1", "get_todays_orders", "{}")]),
            _make_function_call_response([("call_s2", "get_sales_summary", "{}")]),
            _make_text_response("Today has 1 paid order totaling INR 799.00."),
        ]
    )
    seller_provider = OpenAIResponsesProvider(settings=settings, client=seller_client)  # type: ignore[arg-type]
    seller_ctx = AssistantContext(store_id=seeded_store["store_id"], role="seller")

    seller_result = await run_assistant_turn(
        db=db_session,
        context=seller_ctx,
        user_message="How are today's orders and sales?",
        provider=seller_provider,
    )
    assert seller_result.iterations == 3
    assert [tc.tool_name for tc in seller_result.tool_calls] == [
        "get_todays_orders",
        "get_sales_summary",
    ]
    assert all(tc.status == "executed" for tc in seller_result.tool_calls)
    sales_output = json.loads(seller_client.responses.calls[2]["input"][-1]["output"])
    assert sales_output["result"]["successful_order_count"] == 1
    assert sales_output["result"]["sales_by_currency"][0]["total_sales"] == "799.00"


@pytest.mark.anyio
async def test_unknown_invalid_and_unauthorized_tool_call_rejections(
    db_session: Session,
    seeded_store: dict[str, uuid.UUID],
) -> None:
    fake_client = FakeAsyncOpenAI(
        [
            _make_function_call_response(
                [
                    ("call_unknown", "drop_all_tables", "{}"),
                    ("call_unauth", "get_sales_summary", "{}"),
                    ("call_bad_json", "search_products", "{not-json"),
                    (
                        "call_injected_store",
                        "search_products",
                        json.dumps({"store_id": str(uuid.uuid4()), "query": "tea"}),
                    ),
                ]
            ),
            _make_text_response(
                "I cannot perform those actions or override store access."
            ),
        ]
    )
    settings = OpenAISettings(api_key="sk-test-dummy", model="gpt-6-luna")  # type: ignore[arg-type]
    provider = OpenAIResponsesProvider(settings=settings, client=fake_client)  # type: ignore[arg-type]
    ctx = AssistantContext(store_id=seeded_store["store_id"], role="buyer")

    result = await run_assistant_turn(
        db=db_session,
        context=ctx,
        user_message="Run admin tools on another store",
        provider=provider,
    )

    assert len(result.tool_calls) == 4
    assert [tc.status for tc in result.tool_calls] == [
        "rejected",
        "rejected",
        "rejected",
        "rejected",
    ]
    assert [tc.error_type for tc in result.tool_calls] == [
        "not_found",
        "permission_denied",
        "invalid_arguments",
        "invalid_arguments",
    ]


@pytest.mark.anyio
async def test_max_iteration_enforcement(
    db_session: Session,
    seeded_store: dict[str, uuid.UUID],
) -> None:
    fake_client = FakeAsyncOpenAI(
        [
            _make_function_call_response([("call_1", "search_products", '{"query": "Tea"}')]),
            _make_function_call_response([("call_2", "search_products", '{"query": "Tea"}')]),
        ]
    )
    settings = OpenAISettings(api_key="sk-test-dummy", model="gpt-6-luna")  # type: ignore[arg-type]
    provider = OpenAIResponsesProvider(settings=settings, client=fake_client)  # type: ignore[arg-type]
    service = AssistantService(provider=provider, max_iterations=2)

    ctx = AssistantContext(store_id=seeded_store["store_id"], role="buyer")
    with pytest.raises(AssistantMaxIterationsError):
        await service.run_turn(
            db=db_session,
            context=ctx,
            user_message="Keep searching",
        )


@pytest.mark.anyio
async def test_provider_errors_timeouts_rate_limits_and_malformed_outputs(
    db_session: Session,
    seeded_store: dict[str, uuid.UUID],
) -> None:
    settings = OpenAISettings(api_key="sk-test-dummy", model="gpt-6-luna")  # type: ignore[arg-type]
    ctx = AssistantContext(store_id=seeded_store["store_id"], role="buyer")
    dummy_request = httpx2.Request("POST", "https://api.openai.com/v1/responses")

    # Timeout
    timeout_provider = OpenAIResponsesProvider(
        settings=settings,
        client=FakeAsyncOpenAI([APITimeoutError(request=dummy_request)]),  # type: ignore[arg-type]
    )
    with pytest.raises(AssistantProviderTimeoutError):
        await run_assistant_turn(
            db=db_session,
            context=ctx,
            user_message="Hi",
            provider=timeout_provider,
        )

    # Rate limit
    rate_resp = httpx2.Response(429, request=dummy_request)
    rate_provider = OpenAIResponsesProvider(
        settings=settings,
        client=FakeAsyncOpenAI(
            [RateLimitError("Rate limited", response=rate_resp, body=None)]
        ),  # type: ignore[arg-type]
    )
    with pytest.raises(AssistantProviderRateLimitError):
        await run_assistant_turn(
            db=db_session,
            context=ctx,
            user_message="Hi",
            provider=rate_provider,
        )

    # Auth error
    auth_resp = httpx2.Response(401, request=dummy_request)
    auth_provider = OpenAIResponsesProvider(
        settings=settings,
        client=FakeAsyncOpenAI(
            [AuthenticationError("Bad key", response=auth_resp, body=None)]
        ),  # type: ignore[arg-type]
    )
    with pytest.raises(AssistantConfigurationError):
        await run_assistant_turn(
            db=db_session,
            context=ctx,
            user_message="Hi",
            provider=auth_provider,
        )

    # Connection error
    conn_provider = OpenAIResponsesProvider(
        settings=settings,
        client=FakeAsyncOpenAI([APIConnectionError(request=dummy_request)]),  # type: ignore[arg-type]
    )
    with pytest.raises(AssistantProviderError):
        await run_assistant_turn(
            db=db_session,
            context=ctx,
            user_message="Hi",
            provider=conn_provider,
        )

    # Malformed function_call output (non-string arguments)
    malformed = SimpleNamespace(
        id="resp_bad",
        status="completed",
        output_text="",
        output=[
            SimpleNamespace(
                type="function_call",
                call_id="call_bad",
                name="search_products",
                arguments={"not": "a-json-string"},
            )
        ],
    )
    malformed_provider = OpenAIResponsesProvider(
        settings=settings,
        client=FakeAsyncOpenAI([malformed]),  # type: ignore[arg-type]
    )
    with pytest.raises(AssistantProviderError):
        await run_assistant_turn(
            db=db_session,
            context=ctx,
            user_message="Hi",
            provider=malformed_provider,
        )

    # Empty response output
    empty_provider = OpenAIResponsesProvider(
        settings=settings,
        client=FakeAsyncOpenAI([_make_text_response("   ")]),  # type: ignore[arg-type]
    )
    with pytest.raises(AssistantProviderError):
        await run_assistant_turn(
            db=db_session,
            context=ctx,
            user_message="Hi",
            provider=empty_provider,
        )

    # Blank user message rejected
    with pytest.raises(AssistantValidationError):
        await run_assistant_turn(
            db=db_session,
            context=ctx,
            user_message="   ",
            provider=empty_provider,
        )
