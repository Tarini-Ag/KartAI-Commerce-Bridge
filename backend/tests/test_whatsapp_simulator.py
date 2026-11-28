"""Integration tests for WhatsApp Simulator (Demo Mode) routes."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from app.api.v1.whatsapp_simulator import get_simulator_assistant_provider_override
from app.assistant.permissions import AssistantProviderError
from app.assistant.providers.base import ProviderToolCall, ProviderTurnResult
from app.assistant.registry import ToolDefinition
from app.db import SessionLocal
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
