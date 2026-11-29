"""Integration tests for WhatsApp Simulator (Demo Mode) routes."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from google.genai import errors as genai_errors
from sqlalchemy import delete, event, func, select

from app.api.v1.whatsapp_simulator import get_simulator_assistant_provider_override
from app.assistant.permissions import AssistantProviderError
from app.assistant.providers.base import ProviderToolCall, ProviderTurnResult
from app.assistant.registry import ToolDefinition
from app.db import SessionLocal, get_engine
from app.main import app
from app.models.channel import Channel
from app.models.conversation import Conversation
from app.models.customer import Customer
from app.models.inventory import Inventory
from app.models.message import Message
from app.models.order import Order
from app.models.order_item import OrderItem
from app.models.product import Product
from app.models.seller import Seller
from app.models.store import Store


class FakeBuyerAssistantProvider:
    """Deterministic async AssistantProvider for buyer WhatsApp simulator tests."""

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
            raise AssertionError("FakeBuyerAssistantProvider script exhausted.")
        nxt = self._script.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


@pytest.fixture()
def simulator_env(monkeypatch: pytest.MonkeyPatch):
    """Create isolated demo store, products (including silver earrings under 500), and inventory."""
    suffix = uuid.uuid4().hex[:8]
    with SessionLocal() as db:
        seller = Seller(
            name=f"Sim Seller {suffix}",
            email=f"sim-seller-{suffix}@example.com",
            phone="+919800000301",
            status="active",
        )
        db.add(seller)
        db.flush()

        demo_store = Store(
            seller_id=seller.id,
            name=f"Sim Demo Store {suffix}",
            slug=f"sim-demo-{suffix}",
            default_currency="INR",
            timezone="Asia/Kolkata",
            is_active=True,
        )
        other_store = Store(
            seller_id=seller.id,
            name=f"Sim Other Store {suffix}",
            slug=f"sim-other-{suffix}",
            default_currency="INR",
            timezone="Asia/Kolkata",
            is_active=True,
        )
        db.add_all([demo_store, other_store])
        db.flush()

        studs = Product(
            store_id=demo_store.id,
            name="Oxidized Silver Stud Earrings",
            sku=f"SIM-SLV-1-{suffix}",
            category="Earrings",
            price=Decimal("399.00"),
            currency="INR",
            is_active=True,
        )
        drops = Product(
            store_id=demo_store.id,
            name="Handmade Silver Drop Earrings",
            sku=f"SIM-SLV-2-{suffix}",
            category="Earrings",
            price=Decimal("499.00"),
            currency="INR",
            is_active=True,
        )
        expensive_bangle = Product(
            store_id=demo_store.id,
            name="Silver Bridal Bangle",
            sku=f"SIM-SLV-3-{suffix}",
            category="Bangles",
            price=Decimal("1250.00"),
            currency="INR",
            is_active=True,
        )
        db.add_all([studs, drops, expensive_bangle])
        db.flush()

        inv_studs = Inventory(
            store_id=demo_store.id,
            product_id=studs.id,
            available_quantity=4,
            low_stock_threshold=2,
        )
        inv_drops = Inventory(
            store_id=demo_store.id,
            product_id=drops.id,
            available_quantity=1,
            low_stock_threshold=1,
        )
        inv_bangle = Inventory(
            store_id=demo_store.id,
            product_id=expensive_bangle.id,
            available_quantity=5,
            low_stock_threshold=1,
        )
        db.add_all([inv_studs, inv_drops, inv_bangle])
        db.commit()

        fixture_data = {
            "seller_id": seller.id,
            "demo_store_id": demo_store.id,
            "other_store_id": other_store.id,
            "studs_id": studs.id,
            "drops_id": drops.id,
            "bangle_id": expensive_bangle.id,
        }

    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("ENABLE_DEMO_STORE", "true")
    monkeypatch.setenv("DEMO_STORE_ID", str(fixture_data["demo_store_id"]))

    def install_provider(provider: FakeBuyerAssistantProvider):
        app.dependency_overrides[get_simulator_assistant_provider_override] = lambda: provider
        return provider

    try:
        with TestClient(app) as client:
            yield client, fixture_data, install_provider
    finally:
        app.dependency_overrides.pop(get_simulator_assistant_provider_override, None)
        with SessionLocal() as cleanup_db:
            store_ids = [fixture_data["demo_store_id"], fixture_data["other_store_id"]]
            cleanup_db.execute(delete(Message).where(Message.store_id.in_(store_ids)))
            order_ids = list(
                cleanup_db.scalars(select(Order.id).where(Order.store_id.in_(store_ids)))
            )
            if order_ids:
                cleanup_db.execute(
                    delete(OrderItem).where(OrderItem.order_id.in_(order_ids))
                )
            cleanup_db.execute(delete(Order).where(Order.store_id.in_(store_ids)))
            cleanup_db.execute(
                delete(Conversation).where(Conversation.store_id.in_(store_ids))
            )
            cleanup_db.execute(delete(Channel).where(Channel.store_id.in_(store_ids)))
            cleanup_db.execute(delete(Inventory).where(Inventory.store_id.in_(store_ids)))
            cleanup_db.execute(delete(Product).where(Product.store_id.in_(store_ids)))
            cleanup_db.execute(delete(Customer).where(Customer.store_id.in_(store_ids)))
            cleanup_db.execute(delete(Store).where(Store.id.in_(store_ids)))
            cleanup_db.execute(delete(Seller).where(Seller.id == fixture_data["seller_id"]))
            cleanup_db.commit()


def test_whatsapp_simulator_full_buyer_to_seller_order_flow_and_persistence(
    simulator_env,
):
    client, ids, install_provider = simulator_env
    store_id = str(ids["demo_store_id"])

    # 1. Start a new WhatsApp simulator conversation -> creates customer & welcome message
    start_resp = client.post(
        "/api/v1/simulator/whatsapp/conversations",
        json={
            "store_id": store_id,
            "name": "Ananya Rao",
            "phone": "+91 98765-00112",
        },
    )
    assert start_resp.status_code == 201
    conv_detail = start_resp.json()
    conv_id = conv_detail["conversation"]["id"]
    customer_id = conv_detail["conversation"]["customer"]["id"]
    assert conv_detail["conversation"]["customer"]["phone"] == "+919876500112"
    assert conv_detail["conversation"]["customer"]["whatsapp_id"] == "919876500112"
    assert len(conv_detail["messages"]) == 1

    # Starting again with the same phone reuses the existing customer and open thread
    resume_resp = client.post(
        "/api/v1/simulator/whatsapp/conversations",
        json={
            "store_id": store_id,
            "name": "Ananya Rao",
            "phone": "+919876500112",
        },
    )
    assert resume_resp.status_code == 200
    assert resume_resp.json()["conversation"]["id"] == conv_id
    assert resume_resp.json()["conversation"]["customer"]["id"] == customer_id

    # 2. Buyer searches: "Show me silver earrings under 500." using mocked LLM calling search_products
    provider = install_provider(
        FakeBuyerAssistantProvider(
            [
                ProviderTurnResult(
                    response_id="sim_llm_1",
                    output_text=None,
                    tool_calls=[
                        ProviderToolCall(
                            call_id="call_search_1",
                            name="search_products",
                            arguments_json='{"query": "Earrings", "max_price": "500.00"}',
                        )
                    ],
                ),
                ProviderTurnResult(
                    response_id="sim_llm_2",
                    output_text="Here are our silver earrings under ₹500.",
                ),
            ]
        )
    )
    msg_resp = client.post(
        f"/api/v1/simulator/whatsapp/conversations/{conv_id}/messages",
        json={
            "store_id": store_id,
            "message": "Show me silver earrings under 500.",
        },
    )
    assert msg_resp.status_code == 200
    appended = msg_resp.json()["appended_messages"]
    assert len(appended) == 2
    assert appended[1]["body"] == "Here are our silver earrings under ₹500."
    product_cards = appended[1]["payload_json"]["products"]
    returned_ids = {p["product_id"] for p in product_cards}
    assert str(ids["studs_id"]) in returned_ids
    assert str(ids["drops_id"]) in returned_ids
    assert str(ids["bangle_id"]) not in returned_ids
    assert sorted(provider.calls[0]["tool_names"]) == [
        "check_stock_availability",
        "search_products",
        "track_order",
    ]

    # 3. Check insufficient stock via select-product check-stock
    low_stock_check = client.post(
        f"/api/v1/simulator/whatsapp/conversations/{conv_id}/check-stock",
        json={
            "store_id": store_id,
            "product_id": str(ids["studs_id"]),
            "quantity": 10,
        },
    )
    assert low_stock_check.status_code == 200
    stock_payload = low_stock_check.json()["appended_messages"][1]["payload_json"]
    assert stock_payload["can_order"] is False
    assert stock_payload["available_quantity"] == 4

    # Attempting confirm-order with insufficient stock fails cleanly (400), no order created
    bad_order_resp = client.post(
        f"/api/v1/simulator/whatsapp/conversations/{conv_id}/confirm-order",
        json={
            "store_id": store_id,
            "checkout_token": str(uuid.uuid4()),
            "product_id": str(ids["studs_id"]),
            "quantity": 10,
            "delivery_address": "12 Church Street, Bengaluru",
        },
    )
    assert bad_order_resp.status_code == 400
    assert "Insufficient stock" in bad_order_resp.json()["detail"]

    # 4. Select valid quantity (2) -> check-stock approves -> confirm-order places real order
    valid_check = client.post(
        f"/api/v1/simulator/whatsapp/conversations/{conv_id}/check-stock",
        json={
            "store_id": store_id,
            "product_id": str(ids["studs_id"]),
            "quantity": 2,
        },
    )
    assert valid_check.status_code == 200
    assert valid_check.json()["appended_messages"][1]["payload_json"]["can_order"] is True

    checkout_token = uuid.uuid4()
    confirm_payload = {
        "store_id": store_id,
        "checkout_token": str(checkout_token),
        "product_id": str(ids["studs_id"]),
        "quantity": 2,
        "delivery_address": "12 Church Street, Bengaluru 560001",
    }
    confirm_resp = client.post(
        f"/api/v1/simulator/whatsapp/conversations/{conv_id}/confirm-order",
        json=confirm_payload,
    )
    assert confirm_resp.status_code == 201
    confirm_data = confirm_resp.json()
    assert confirm_data["created_new_order"] is True
    order_info = confirm_data["order"]
    assert order_info["order_number"] == f"CHK-{checkout_token.hex.upper()}"
    assert Decimal(order_info["total_amount"]) == Decimal("798.00")

    # 5. Duplicate checkout_token submission returns 200 idempotently without deducting stock again
    replay_resp = client.post(
        f"/api/v1/simulator/whatsapp/conversations/{conv_id}/confirm-order",
        json=confirm_payload,
    )
    assert replay_resp.status_code == 200
    assert replay_resp.json()["created_new_order"] is False
    assert replay_resp.json()["order"]["order_id"] == order_info["order_id"]

    # 6. Seller Orders & Inventory endpoints reflect the exact order & single stock deduction
    seller_orders = client.get(
        f"/api/v1/orders?store_id={store_id}&search={order_info['order_number']}"
    )
    assert seller_orders.status_code == 200
    assert seller_orders.json()["total"] == 1
    assert seller_orders.json()["items"][0]["conversation_id"] == conv_id
    assert (
        seller_orders.json()["items"][0]["notes"]
        == "Delivery Address: 12 Church Street, Bengaluru 560001"
    )

    seller_inv = client.get(
        f"/api/v1/inventory/product/{ids['studs_id']}?store_id={store_id}"
    )
    assert seller_inv.status_code == 200
    assert seller_inv.json()["available_quantity"] == 2

    # 7. Conversation history persists in PostgreSQL across reloads
    list_resp = client.get(f"/api/v1/simulator/whatsapp/conversations?store_id={store_id}")
    assert list_resp.status_code == 200
    assert len(list_resp.json()["conversations"]) == 1

    thread_resp = client.get(
        f"/api/v1/simulator/whatsapp/conversations/{conv_id}?store_id={store_id}"
    )
    assert thread_resp.status_code == 200
    # 1 welcome + 2 search + 2 bad check + 2 valid check + 2 order confirm = 9 messages
    assert len(thread_resp.json()["messages"]) == 9


def test_whatsapp_simulator_uses_real_catalog_fallback_when_llm_unavailable(
    simulator_env,
):
    client, ids, install_provider = simulator_env
    store_id = str(ids["demo_store_id"])

    start_resp = client.post(
        "/api/v1/simulator/whatsapp/conversations",
        json={
            "store_id": store_id,
            "name": "Fallback Buyer",
            "phone": "+919876500199",
        },
    )
    conv_id = start_resp.json()["conversation"]["id"]

    # Simulate Gemini 503 failure -> simulator falls back to real search_products DB query
    install_provider(
        FakeBuyerAssistantProvider([AssistantProviderError("Gemini service unavailable (HTTP 503).")])
    )
    msg_resp = client.post(
        f"/api/v1/simulator/whatsapp/conversations/{conv_id}/messages",
        json={
            "store_id": store_id,
            "message": "Show me silver earrings under 500.",
        },
    )
    assert msg_resp.status_code == 200
    outbound = msg_resp.json()["appended_messages"][1]
    assert outbound["payload_json"]["assistant_mode"] == "tool_fallback"
    product_ids = {p["product_id"] for p in outbound["payload_json"]["products"]}
    assert str(ids["studs_id"]) in product_ids
    assert str(ids["drops_id"]) in product_ids
    assert str(ids["bangle_id"]) not in product_ids


def test_whatsapp_simulator_enforces_demo_store_and_dev_gates(
    simulator_env,
    monkeypatch: pytest.MonkeyPatch,
):
    client, ids, _ = simulator_env

    # Mismatched store rejected with 403
    mismatch = client.get(
        f"/api/v1/simulator/whatsapp/conversations?store_id={ids['other_store_id']}"
    )
    assert mismatch.status_code == 403

    # Disabled demo mode -> 404
    monkeypatch.setenv("ENABLE_DEMO_STORE", "false")
    disabled = client.get(
        f"/api/v1/simulator/whatsapp/conversations?store_id={ids['demo_store_id']}"
    )
    assert disabled.status_code == 404

    # Production mode -> 404
    monkeypatch.setenv("ENABLE_DEMO_STORE", "true")
    monkeypatch.setenv("APP_ENV", "production")
    prod = client.get(
        f"/api/v1/simulator/whatsapp/conversations?store_id={ids['demo_store_id']}"
    )
    assert prod.status_code == 404


def test_whatsapp_simulator_gemini_within_timeout_and_logs_latency(
    simulator_env,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    from app.assistant.config import GeminiSettings
    from app.assistant.providers.gemini_provider import GeminiInteractionsProvider

    client, ids, _ = simulator_env
    store_id = str(ids["demo_store_id"])
    monkeypatch.setenv("WHATSAPP_SIMULATOR_GEMINI_TIMEOUT_SECONDS", "2.0")

    start_resp = client.post(
        "/api/v1/simulator/whatsapp/conversations",
        json={"store_id": store_id, "name": "Fast Buyer", "phone": "+919876500150"},
    )
    conv_id = start_resp.json()["conversation"]["id"]

    class FastFakeInteractions:
        def __init__(self) -> None:
            self.step = 0

        async def create(self, **kwargs: Any) -> Any:
            await asyncio.sleep(0.02)
            self.step += 1
            if self.step == 1:
                return SimpleNamespace(
                    id="int_fast_1",
                    status="requires_action",
                    output_text=None,
                    steps=[
                        SimpleNamespace(
                            type="function_call",
                            id="fc_fast_1",
                            name="search_products",
                            arguments={"query": "Earrings", "max_price": "500.00"},
                            model_dump=lambda exclude_none=True: {
                                "type": "function_call",
                                "id": "fc_fast_1",
                                "name": "search_products",
                                "arguments": {"query": "Earrings", "max_price": "500.00"},
                            },
                        )
                    ],
                )
            return SimpleNamespace(
                id="int_fast_2",
                status="completed",
                output_text="Found matching silver earrings under INR 500.",
                steps=[],
            )

    fast_provider = GeminiInteractionsProvider(
        settings=GeminiSettings(
            api_key="AIza-fast-sim-secret",  # type: ignore[arg-type]
            model="gemini-3.8-flash",
            timeout_seconds=2.0,
            fail_fast=True,
        ),
        client=SimpleNamespace(aio=SimpleNamespace(interactions=FastFakeInteractions())),  # type: ignore[arg-type]
    )
    app.dependency_overrides[get_simulator_assistant_provider_override] = lambda: fast_provider

    caplog.set_level(logging.INFO, logger="app.api.v1.whatsapp_simulator")
    caplog.clear()

    msg_resp = client.post(
        f"/api/v1/simulator/whatsapp/conversations/{conv_id}/messages",
        json={"store_id": store_id, "message": "Show me silver earrings under 500."},
    )
    assert msg_resp.status_code == 200
    outbound = msg_resp.json()["appended_messages"][1]
    assert outbound["payload_json"]["assistant_mode"] == "llm"
    assert outbound["body"] == "Found matching silver earrings under INR 500."
    product_ids = {p["product_id"] for p in outbound["payload_json"]["products"]}
    assert str(ids["studs_id"]) in product_ids
    assert str(ids["drops_id"]) in product_ids
    assert any(
        getattr(rec, "provider_latency_ms", None) is not None
        for rec in caplog.records
    )


def test_whatsapp_simulator_timeout_and_503_trigger_immediate_real_fallback(
    simulator_env,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    from app.assistant.config import GeminiSettings
    from app.assistant.providers.gemini_provider import GeminiInteractionsProvider

    client, ids, _ = simulator_env
    store_id = str(ids["demo_store_id"])
    monkeypatch.setenv("WHATSAPP_SIMULATOR_GEMINI_TIMEOUT_SECONDS", "0.15")

    start_resp = client.post(
        "/api/v1/simulator/whatsapp/conversations",
        json={"store_id": store_id, "name": "Timeout Buyer", "phone": "+919876500151"},
    )
    conv_id = start_resp.json()["conversation"]["id"]

    # 1. Hanging Gemini exceeds ~0.15s timeout -> immediately cancelled & falls back to real catalog
    class HangingInteractions:
        def __init__(self) -> None:
            self.cancelled = False
            self.completed = False

        async def create(self, **kwargs: Any) -> Any:
            try:
                await asyncio.sleep(8.0)
                self.completed = True
                return SimpleNamespace(id="never", status="completed", output_text="never", steps=[])
            except asyncio.CancelledError:
                self.cancelled = True
                raise

    hanging_interactions = HangingInteractions()
    hanging_provider = GeminiInteractionsProvider(
        settings=GeminiSettings(
            api_key="AIza-hang-secret",  # type: ignore[arg-type]
            model="gemini-3.8-flash",
            timeout_seconds=0.15,
            fail_fast=True,
        ),
        client=SimpleNamespace(aio=SimpleNamespace(interactions=hanging_interactions)),  # type: ignore[arg-type]
    )
    app.dependency_overrides[get_simulator_assistant_provider_override] = lambda: hanging_provider

    caplog.set_level(logging.WARNING, logger="app.api.v1.whatsapp_simulator")
    caplog.clear()

    t0 = time.perf_counter()
    timeout_resp = client.post(
        f"/api/v1/simulator/whatsapp/conversations/{conv_id}/messages",
        json={"store_id": store_id, "message": "Show me silver earrings under 500."},
    )
    elapsed = time.perf_counter() - t0
    assert timeout_resp.status_code == 200
    assert hanging_interactions.cancelled is True
    assert hanging_interactions.completed is False
    assert elapsed < 8.0
    timeout_outbound = timeout_resp.json()["appended_messages"][1]
    assert timeout_outbound["payload_json"]["assistant_mode"] == "tool_fallback"
    product_ids = {p["product_id"] for p in timeout_outbound["payload_json"]["products"]}
    assert str(ids["studs_id"]) in product_ids
    assert str(ids["drops_id"]) in product_ids
    assert str(ids["bangle_id"]) not in product_ids

    timeout_logs = [r for r in caplog.records if getattr(r, "failure_category", None) == "timeout"]
    assert len(timeout_logs) == 1
    assert 100 <= timeout_logs[0].provider_latency_ms < 1000
    assert timeout_logs[0].fallback_latency_ms >= 0
    assert "AIza-hang-secret" not in timeout_logs[0].getMessage()
    assert "+919876500151" not in timeout_logs[0].getMessage()

    # 2. Gemini HTTP 503 via GeminiInteractionsProvider -> fails once and executes order/catalog fallback
    class OutageInteractions:
        def __init__(self) -> None:
            self.calls = 0

        async def create(self, **kwargs: Any) -> Any:
            self.calls += 1
            raise genai_errors.APIError(
                503,
                {"error": {"status": "UNAVAILABLE", "message": "Service Unavailable"}},
            )

    outage_interactions = OutageInteractions()
    outage_provider = GeminiInteractionsProvider(
        settings=GeminiSettings(
            api_key="AIza-outage-secret",  # type: ignore[arg-type]
            model="gemini-3.8-flash",
            timeout_seconds=0.5,
            fail_fast=True,
        ),
        client=SimpleNamespace(aio=SimpleNamespace(interactions=outage_interactions)),  # type: ignore[arg-type]
    )
    app.dependency_overrides[get_simulator_assistant_provider_override] = lambda: outage_provider
    caplog.clear()

    outage_resp = client.post(
        f"/api/v1/simulator/whatsapp/conversations/{conv_id}/messages",
        json={"store_id": store_id, "message": "Show me silver earrings under 500."},
    )
    assert outage_resp.status_code == 200
    assert outage_interactions.calls == 1
    assert outage_resp.json()["appended_messages"][1]["payload_json"]["assistant_mode"] == "tool_fallback"
    outage_logs = [
        r for r in caplog.records if getattr(r, "failure_category", None) == "provider_unavailable"
    ]
    assert len(outage_logs) == 1
    assert outage_logs[0].fallback_latency_ms >= 0


def test_whatsapp_simulator_unexpected_provider_error_hides_internal_details(
    simulator_env,
    caplog: pytest.LogCaptureFixture,
):
    client, ids, _ = simulator_env
    store_id = str(ids["demo_store_id"])

    start_resp = client.post(
        "/api/v1/simulator/whatsapp/conversations",
        json={"store_id": store_id, "name": "Safe Error Buyer", "phone": "+919876500152"},
    )
    conv_id = start_resp.json()["conversation"]["id"]

    class BrokenProvider:
        provider_name = "gemini"
        model_name = "gemini-3.8-flash"

        async def generate_turn(self, **kwargs: Any) -> Any:
            raise RuntimeError("INTERNAL_SECRET_db_password=do_not_expose_xyz")

    app.dependency_overrides[get_simulator_assistant_provider_override] = lambda: BrokenProvider()
    caplog.set_level(logging.WARNING, logger="app.api.v1.whatsapp_simulator")
    caplog.clear()

    msg_resp = client.post(
        f"/api/v1/simulator/whatsapp/conversations/{conv_id}/messages",
        json={"store_id": store_id, "message": "Hello there!"},
    )
    assert msg_resp.status_code == 200
    body_text = msg_resp.text
    assert "INTERNAL_SECRET_db_password" not in body_text
    assert "do_not_expose_xyz" not in body_text
    assert "RuntimeError" not in body_text
    assert msg_resp.json()["appended_messages"][1]["payload_json"]["assistant_mode"] == "provider_unavailable"

    err_logs = [r for r in caplog.records if getattr(r, "failure_category", None) == "unexpected_error"]
    assert len(err_logs) == 1
    assert "INTERNAL_SECRET_db_password" not in err_logs[0].getMessage()
    assert "do_not_expose_xyz" not in err_logs[0].getMessage()
    assert "+919876500152" not in err_logs[0].getMessage()


def test_whatsapp_simulator_query_counts_and_preview_pagination_efficiency(
    simulator_env,
):
    from datetime import datetime, timedelta, timezone

    client, ids, _ = simulator_env
    store_id = str(ids["demo_store_id"])

    start_resp = client.post(
        "/api/v1/simulator/whatsapp/conversations",
        json={"store_id": store_id, "name": "Perf Buyer", "phone": "+919876500188"},
    )
    assert start_resp.status_code == 201
    conv_id = start_resp.json()["conversation"]["id"]

    # Seed 25 newer messages so we can verify bounded history loading (MAX_HISTORY_MESSAGES = 20)
    # and latest-preview DISTINCT ON query correctness (including >120-char truncation).
    with SessionLocal() as seed_db:
        base_time = datetime.now(timezone.utc) + timedelta(seconds=1)
        bulk = []
        for idx in range(25):
            bulk.append(
                Message(
                    store_id=ids["demo_store_id"],
                    conversation_id=uuid.UUID(conv_id),
                    platform="whatsapp",
                    direction="inbound" if idx % 2 == 0 else "outbound",
                    sender_type="customer" if idx % 2 == 0 else "ai",
                    message_type="text",
                    body=f"History message #{idx:02d} " + ("x" * 130 if idx == 24 else ""),
                    payload_json={"demo_mode": True},
                    sent_at=base_time + timedelta(seconds=idx),
                )
            )
        seed_db.add_all(bulk)
        seed_db.commit()

    engine = get_engine()
    sql_statements: list[str] = []

    def _count_sql(conn, cursor, statement, parameters, context, executemany):
        sql_statements.append(statement)

    event.listen(engine, "before_cursor_execute", _count_sql)
    try:
        # 1. Conversation list fetches only latest message previews (no full message history load)
        sql_statements.clear()
        list_resp = client.get(f"/api/v1/simulator/whatsapp/conversations?store_id={store_id}")
        assert list_resp.status_code == 200
        assert len(sql_statements) <= 5
        summary = list_resp.json()["conversations"][0]
        assert summary["last_message_preview"].startswith("History message #24 ")
        assert summary["last_message_preview"].endswith("...")
        assert len(summary["last_message_preview"]) == 120

        # 2. Successful LLM call receives only the latest 20 messages and avoids full history reload
        seen_histories: list[int] = []

        class HistoryInspectingProvider:
            provider_name = "gemini"
            model_name = "mock-gemini"

            async def generate_turn(self, *, input_items, **kwargs: Any) -> ProviderTurnResult:
                # input_items contains bounded prior history + current user message (<= 21)
                seen_histories.append(len(input_items))
                return ProviderTurnResult(response_id="hist_1", output_text="Checked your thread.")

        app.dependency_overrides[get_simulator_assistant_provider_override] = (
            lambda: HistoryInspectingProvider()
        )
        sql_statements.clear()
        hist_resp = client.post(
            f"/api/v1/simulator/whatsapp/conversations/{conv_id}/messages",
            json={"store_id": store_id, "message": "Hi"},
        )
        assert hist_resp.status_code == 200
        assert seen_histories == [21]
        assert len(sql_statements) <= 7

        # 3. Multi-word fallback uses a single SQL product+inventory query (no per-token N+1)
        class OutageProvider:
            provider_name = "gemini"
            model_name = "mock-gemini"

            async def generate_turn(self, **kwargs: Any) -> ProviderTurnResult:
                raise AssistantProviderError("mock 503")

        app.dependency_overrides[get_simulator_assistant_provider_override] = lambda: OutageProvider()
        sql_statements.clear()
        fallback_resp = client.post(
            f"/api/v1/simulator/whatsapp/conversations/{conv_id}/messages",
            json={"store_id": store_id, "message": "Show me silver earrings under 500."},
        )
        assert fallback_resp.status_code == 200
        assert len(sql_statements) <= 9
        cards = fallback_resp.json()["appended_messages"][1]["payload_json"]["products"]
        returned_ids = {p["product_id"] for p in cards}
        assert str(ids["studs_id"]) in returned_ids
        assert str(ids["drops_id"]) in returned_ids
        assert str(ids["bangle_id"]) not in returned_ids

        # 4. Stock check & order confirm avoid redundant lookups and post-commit conversation reloads
        sql_statements.clear()
        stock_resp = client.post(
            f"/api/v1/simulator/whatsapp/conversations/{conv_id}/check-stock",
            json={"store_id": store_id, "product_id": str(ids["studs_id"]), "quantity": 1},
        )
        assert stock_resp.status_code == 200
        assert len(sql_statements) <= 8

        sql_statements.clear()
        order_resp = client.post(
            f"/api/v1/simulator/whatsapp/conversations/{conv_id}/confirm-order",
            json={
                "store_id": store_id,
                "checkout_token": str(uuid.uuid4()),
                "product_id": str(ids["studs_id"]),
                "quantity": 1,
                "delivery_address": "100 Indiranagar, Bengaluru",
            },
        )
        assert order_resp.status_code == 201
        assert len(sql_statements) <= 15
    finally:
        event.remove(engine, "before_cursor_execute", _count_sql)


def test_whatsapp_simulator_buyer_friendly_confirmation_and_natural_order_tracking(
    simulator_env,
):
    client, ids, install_provider = simulator_env
    store_id = str(ids["demo_store_id"])

    # Buyer A with no orders yet receives truthful DB-backed response on tracking query
    start_a = client.post(
        "/api/v1/simulator/whatsapp/conversations",
        json={"store_id": store_id, "name": "Meera Nair", "phone": "+919876500301"},
    )
    assert start_a.status_code == 201
    conv_a = start_a.json()["conversation"]["id"]

    install_provider(
        FakeBuyerAssistantProvider(
            [AssistantProviderError("Gemini service unavailable (HTTP 503).")]
        )
    )
    no_order_track = client.post(
        f"/api/v1/simulator/whatsapp/conversations/{conv_a}/messages",
        json={"store_id": store_id, "message": "Where is my order?"},
    )
    assert no_order_track.status_code == 200
    no_order_body = no_order_track.json()["appended_messages"][1]["body"]
    assert "haven't placed an order" in no_order_body.lower()

    # Buyer B places an order -> natural WhatsApp confirmation without seller/inventory links
    start_b = client.post(
        "/api/v1/simulator/whatsapp/conversations",
        json={"store_id": store_id, "name": "Kiran Patel", "phone": "+919876500302"},
    )
    assert start_b.status_code == 201
    conv_b = start_b.json()["conversation"]["id"]

    checkout_token = uuid.uuid4()
    confirm_resp = client.post(
        f"/api/v1/simulator/whatsapp/conversations/{conv_b}/confirm-order",
        json={
            "store_id": store_id,
            "checkout_token": str(checkout_token),
            "product_id": str(ids["drops_id"]),
            "quantity": 1,
            "delivery_address": "Mayapuri, New Delhi",
        },
    )
    assert confirm_resp.status_code == 201
    confirm_json = confirm_resp.json()
    order_info = confirm_json["order"]
    outbound_confirm = confirm_json["appended_messages"][1]
    confirm_text = outbound_confirm["body"]

    assert "Your order has been placed successfully!" in confirm_text
    assert f"Order ID: #{order_info['order_number']}" in confirm_text
    assert "Handmade Silver Drop Earrings × 1" in confirm_text
    assert "Total: ₹499" in confirm_text
    assert "Delivery Address: Mayapuri, New Delhi" in confirm_text
    assert "Status: Pending" in confirm_text
    assert "Thank you for shopping with us!" in confirm_text
    assert "Seller Orders" not in confirm_text
    assert "Updated Inventory" not in confirm_text
    assert outbound_confirm["payload_json"]["delivery_address"] == "Mayapuri, New Delhi"

    # Seller updates order status to confirmed in seller API -> buyer tracking reflects live DB status
    patch_resp = client.patch(
        f"/api/v1/orders/{order_info['order_id']}?store_id={store_id}",
        json={"status": "confirmed"},
    )
    assert patch_resp.status_code == 200

    for prompt in (
        "Where is my order?",
        "Track my order.",
        "What is my order status?",
    ):
        install_provider(
            FakeBuyerAssistantProvider(
                [AssistantProviderError("Gemini service unavailable (HTTP 503).")]
            )
        )
        track_resp = client.post(
            f"/api/v1/simulator/whatsapp/conversations/{conv_b}/messages",
            json={"store_id": store_id, "message": prompt},
        )
        assert track_resp.status_code == 200
        track_msg = track_resp.json()["appended_messages"][1]
        assert f"#{order_info['order_number']}" in track_msg["body"]
        assert "Status: Confirmed" in track_msg["body"]
        assert track_msg["payload_json"]["tracked_order"]["status"] == "confirmed"
        assert "delivered by" not in track_msg["body"].lower()
        assert "awb" not in track_msg["body"].lower()

    # Buyer A still cannot see Buyer B's order
    install_provider(
        FakeBuyerAssistantProvider(
            [AssistantProviderError("Gemini service unavailable (HTTP 503).")]
        )
    )
    cross_track = client.post(
        f"/api/v1/simulator/whatsapp/conversations/{conv_a}/messages",
        json={"store_id": store_id, "message": "What is my order status?"},
    )
    assert cross_track.status_code == 200
    assert order_info["order_number"] not in cross_track.json()["appended_messages"][1]["body"]
