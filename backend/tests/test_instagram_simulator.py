"""Integration tests for Instagram DM Simulator (Demo Mode) routes."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.api.v1.instagram_simulator import (
    get_instagram_simulator_assistant_provider_override,
)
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


class FakeInstagramBuyerProvider:
    """Deterministic async AssistantProvider for buyer Instagram DM tests."""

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
            raise AssertionError("FakeInstagramBuyerProvider script exhausted.")
        nxt = self._script.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


@pytest.fixture()
def instagram_simulator_env(monkeypatch: pytest.MonkeyPatch):
    """Create isolated demo store, other store, catalog products, and inventory."""
    suffix = uuid.uuid4().hex[:8]
    with SessionLocal() as db:
        seller = Seller(
            name=f"IG Seller {suffix}",
            email=f"ig-seller-{suffix}@example.com",
            phone="+919800000401",
            status="active",
        )
        db.add(seller)
        db.flush()

        demo_store = Store(
            seller_id=seller.id,
            name=f"IG Demo Store {suffix}",
            slug=f"ig-demo-{suffix}",
            default_currency="INR",
            timezone="Asia/Kolkata",
            is_active=True,
        )
        other_store = Store(
            seller_id=seller.id,
            name=f"IG Other Store {suffix}",
            slug=f"ig-other-{suffix}",
            default_currency="INR",
            timezone="Asia/Kolkata",
            is_active=True,
        )
        db.add_all([demo_store, other_store])
        db.flush()

        studs = Product(
            store_id=demo_store.id,
            name="Minimalist Silver Stud Earrings",
            sku=f"IG-SLV-1-{suffix}",
            category="Jewellery",
            price=Decimal("299.00"),
            currency="INR",
            is_active=True,
        )
        drops = Product(
            store_id=demo_store.id,
            name="Handmade Silver Drop Earrings",
            sku=f"IG-SLV-2-{suffix}",
            category="Jewellery",
            price=Decimal("479.00"),
            currency="INR",
            is_active=True,
        )
        bangle = Product(
            store_id=demo_store.id,
            name="Silver Bridal Bangle",
            sku=f"IG-SLV-3-{suffix}",
            category="Jewellery",
            price=Decimal("1299.00"),
            currency="INR",
            is_active=True,
        )
        db.add_all([studs, drops, bangle])
        db.flush()

        inv_studs = Inventory(
            store_id=demo_store.id,
            product_id=studs.id,
            available_quantity=5,
            low_stock_threshold=2,
        )
        inv_drops = Inventory(
            store_id=demo_store.id,
            product_id=drops.id,
            available_quantity=3,
            low_stock_threshold=2,
        )
        inv_bangle = Inventory(
            store_id=demo_store.id,
            product_id=bangle.id,
            available_quantity=6,
            low_stock_threshold=2,
        )
        db.add_all([inv_studs, inv_drops, inv_bangle])
        db.commit()

        fixture_data = {
            "seller_id": seller.id,
            "demo_store_id": demo_store.id,
            "other_store_id": other_store.id,
            "studs_id": studs.id,
            "drops_id": drops.id,
            "bangle_id": bangle.id,
        }

    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("ENABLE_DEMO_STORE", "true")
    monkeypatch.setenv("DEMO_STORE_ID", str(fixture_data["demo_store_id"]))

    def install_ig_provider(provider: Any):
        app.dependency_overrides[
            get_instagram_simulator_assistant_provider_override
        ] = lambda: provider
        return provider

    def install_wa_provider(provider: Any):
        app.dependency_overrides[get_simulator_assistant_provider_override] = (
            lambda: provider
        )
        return provider

    try:
        with TestClient(app) as client:
            yield client, fixture_data, install_ig_provider, install_wa_provider
    finally:
        app.dependency_overrides.pop(
            get_instagram_simulator_assistant_provider_override, None
        )
        app.dependency_overrides.pop(get_simulator_assistant_provider_override, None)
        with SessionLocal() as cleanup_db:
            store_ids = [fixture_data["demo_store_id"], fixture_data["other_store_id"]]
            cleanup_db.execute(delete(Message).where(Message.store_id.in_(store_ids)))
            order_ids = list(
                cleanup_db.scalars(
                    select(Order.id).where(Order.store_id.in_(store_ids))
                )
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
            cleanup_db.execute(
                delete(Inventory).where(Inventory.store_id.in_(store_ids))
            )
            cleanup_db.execute(delete(Product).where(Product.store_id.in_(store_ids)))
            cleanup_db.execute(
                delete(Customer).where(Customer.store_id.in_(store_ids))
            )
            cleanup_db.execute(delete(Store).where(Store.id.in_(store_ids)))
            cleanup_db.execute(
                delete(Seller).where(Seller.id == fixture_data["seller_id"])
            )
            cleanup_db.commit()


def test_instagram_simulator_full_commerce_workflow_and_persistence(
    instagram_simulator_env,
):
    client, ids, install_ig_provider, _ = instagram_simulator_env
    store_id = str(ids["demo_store_id"])

    # 1. Create an Instagram conversation with @handle normalization
    start_resp = client.post(
        "/api/v1/simulator/instagram/conversations",
        json={
            "store_id": store_id,
            "instagram_handle": "@Ananya.Style",
            "name": "Ananya Style",
        },
    )
    assert start_resp.status_code == 201
    detail = start_resp.json()
    conv_id = detail["conversation"]["id"]
    cust_id = detail["conversation"]["customer"]["id"]
    assert detail["conversation"]["customer"]["instagram_id"] == "ananya.style"
    assert detail["conversation"]["customer"]["name"] == "Ananya Style"
    assert detail["conversation"]["customer"]["phone"] is None
    assert len(detail["messages"]) == 1

    # Resuming with same handle reuses customer without overwriting verified name
    resume_resp = client.post(
        "/api/v1/simulator/instagram/conversations",
        json={
            "store_id": store_id,
            "instagram_handle": "ANANYA.STYLE",
            "name": "Different Unverified Name",
        },
    )
    assert resume_resp.status_code == 200
    assert resume_resp.json()["conversation"]["id"] == conv_id
    assert resume_resp.json()["conversation"]["customer"]["id"] == cust_id
    assert resume_resp.json()["conversation"]["customer"]["name"] == "Ananya Style"

    # 2. Product search & budget-based discovery (both LLM tool call and fallback)
    provider = install_ig_provider(
        FakeInstagramBuyerProvider(
            [
                ProviderTurnResult(
                    response_id="ig_llm_1",
                    output_text=None,
                    tool_calls=[
                        ProviderToolCall(
                            call_id="call_ig_search",
                            name="search_products",
                            arguments_json='{"query": "Silver", "max_price": "500.00"}',
                        )
                    ],
                ),
                ProviderTurnResult(
                    response_id="ig_llm_2",
                    output_text="Here are our silver earrings under ₹500!",
                ),
            ]
        )
    )
    llm_search = client.post(
        f"/api/v1/simulator/instagram/conversations/{conv_id}/messages",
        json={"store_id": store_id, "message": "Show me silver earrings under 500."},
    )
    assert llm_search.status_code == 200
    llm_cards = llm_search.json()["appended_messages"][1]["payload_json"]["products"]
    llm_ids = {p["product_id"] for p in llm_cards}
    assert str(ids["studs_id"]) in llm_ids
    assert str(ids["drops_id"]) in llm_ids
    assert str(ids["bangle_id"]) not in llm_ids
    assert sorted(provider.calls[0]["tool_names"]) == [
        "check_stock_availability",
        "search_products",
        "track_order",
    ]

    # Budget search under deterministic fallback
    install_ig_provider(
        FakeInstagramBuyerProvider(
            [AssistantProviderError("Gemini service unavailable (HTTP 503).")]
        )
    )
    fb_search = client.post(
        f"/api/v1/simulator/instagram/conversations/{conv_id}/messages",
        json={"store_id": store_id, "message": "Find earrings under 500"},
    )
    assert fb_search.status_code == 200
    fb_msg = fb_search.json()["appended_messages"][1]
    assert fb_msg["payload_json"]["assistant_mode"] == "tool_fallback"
    fb_ids = {p["product_id"] for p in fb_msg["payload_json"]["products"]}
    assert str(ids["studs_id"]) in fb_ids
    assert str(ids["drops_id"]) in fb_ids
    assert str(ids["bangle_id"]) not in fb_ids

    # 3. Live inventory check & insufficient-stock handling
    bad_stock = client.post(
        f"/api/v1/simulator/instagram/conversations/{conv_id}/check-stock",
        json={
            "store_id": store_id,
            "product_id": str(ids["studs_id"]),
            "quantity": 12,
        },
    )
    assert bad_stock.status_code == 200
    assert bad_stock.json()["appended_messages"][1]["payload_json"]["can_order"] is False
    assert bad_stock.json()["appended_messages"][1]["payload_json"]["available_quantity"] == 5

    insufficient_confirm = client.post(
        f"/api/v1/simulator/instagram/conversations/{conv_id}/confirm-order",
        json={
            "store_id": store_id,
            "checkout_token": str(uuid.uuid4()),
            "product_id": str(ids["studs_id"]),
            "quantity": 12,
            "delivery_address": "Mayapuri, New Delhi",
            "phone": "+91 98765-00777",
        },
    )
    assert insufficient_confirm.status_code == 400
    assert "Insufficient stock" in insufficient_confirm.json()["detail"]

    # Confirming without a phone number when customer has no phone yet returns 400 cleanly
    missing_phone_confirm = client.post(
        f"/api/v1/simulator/instagram/conversations/{conv_id}/confirm-order",
        json={
            "store_id": store_id,
            "checkout_token": str(uuid.uuid4()),
            "product_id": str(ids["studs_id"]),
            "quantity": 2,
            "delivery_address": "Mayapuri, New Delhi",
        },
    )
    assert missing_phone_confirm.status_code == 400

    # 4. Successful live stock check + checkout + inventory deduction + idempotency
    ok_stock = client.post(
        f"/api/v1/simulator/instagram/conversations/{conv_id}/check-stock",
        json={
            "store_id": store_id,
            "product_id": str(ids["studs_id"]),
            "quantity": 2,
        },
    )
    assert ok_stock.status_code == 200
    assert ok_stock.json()["appended_messages"][1]["payload_json"]["can_order"] is True

    checkout_token = uuid.uuid4()
    confirm_payload = {
        "store_id": store_id,
        "checkout_token": str(checkout_token),
        "product_id": str(ids["studs_id"]),
        "quantity": 2,
        "delivery_address": "Mayapuri, New Delhi",
        "phone": "+91 98765-00777",
    }
    confirm_resp = client.post(
        f"/api/v1/simulator/instagram/conversations/{conv_id}/confirm-order",
        json=confirm_payload,
    )
    assert confirm_resp.status_code == 201
    confirm_data = confirm_resp.json()
    assert confirm_data["created_new_order"] is True
    assert confirm_data["conversation"]["customer"]["phone"] == "+919876500777"
    order_info = confirm_data["order"]
    assert Decimal(order_info["total_amount"]) == Decimal("598.00")

    confirm_text = confirm_data["appended_messages"][1]["body"]
    assert "Your order has been placed successfully!" in confirm_text
    assert f"Order ID: #{order_info['order_number']}" in confirm_text
    assert "Minimalist Silver Stud Earrings × 2" in confirm_text
    assert "Total: ₹598" in confirm_text
    assert "Delivery Address: Mayapuri, New Delhi" in confirm_text
    assert "Status: Pending" in confirm_text
    assert "Seller Orders" not in confirm_text
    assert "Inventory" not in confirm_text

    # Idempotent replay does not duplicate order or deduct stock again
    replay_resp = client.post(
        f"/api/v1/simulator/instagram/conversations/{conv_id}/confirm-order",
        json=confirm_payload,
    )
    assert replay_resp.status_code == 200
    assert replay_resp.json()["created_new_order"] is False
    assert replay_resp.json()["order"]["order_id"] == order_info["order_id"]

    # Inventory decreased once (5 -> 3)
    inv_resp = client.get(
        f"/api/v1/inventory/product/{ids['studs_id']}?store_id={store_id}"
    )
    assert inv_resp.status_code == 200
    assert inv_resp.json()["available_quantity"] == 3

    # Order appears in Seller Orders linked to Instagram channel & conversation
    seller_orders = client.get(
        f"/api/v1/orders?store_id={store_id}&search={order_info['order_number']}"
    )
    assert seller_orders.status_code == 200
    assert seller_orders.json()["total"] == 1
    order_row = seller_orders.json()["items"][0]
    assert order_row["conversation_id"] == conv_id
    assert order_row["channel_id"] == detail["conversation"]["channel_id"]
    assert order_row["notes"] == "Delivery Address: Mayapuri, New Delhi"

    # 5. Natural-language order tracking reflects real DB updates
    patch_resp = client.patch(
        f"/api/v1/orders/{order_info['order_id']}?store_id={store_id}",
        json={"status": "paid"},
    )
    assert patch_resp.status_code == 200

    for track_prompt in ("Where is my order?", "What is my order status?"):
        install_ig_provider(
            FakeInstagramBuyerProvider(
                [AssistantProviderError("Gemini rate limit exceeded.")]
            )
        )
        track_resp = client.post(
            f"/api/v1/simulator/instagram/conversations/{conv_id}/messages",
            json={"store_id": store_id, "message": track_prompt},
        )
        assert track_resp.status_code == 200
        track_msg = track_resp.json()["appended_messages"][1]
        assert f"#{order_info['order_number']}" in track_msg["body"]
        assert "Status: Paid" in track_msg["body"]
        assert track_msg["payload_json"]["tracked_order"]["status"] == "paid"

    # 6. Conversation messages persist across reloads
    list_resp = client.get(
        f"/api/v1/simulator/instagram/conversations?store_id={store_id}"
    )
    assert list_resp.status_code == 200
    assert len(list_resp.json()["conversations"]) == 1

    thread_resp = client.get(
        f"/api/v1/simulator/instagram/conversations/{conv_id}?store_id={store_id}"
    )
    assert thread_resp.status_code == 200
    # 1 welcome + 2 llm search + 2 fb search + 2 bad check + 2 ok check + 2 confirm + 4 tracking = 15
    assert len(thread_resp.json()["messages"]) == 15


def test_instagram_identity_reuse_privacy_and_whatsapp_separation(
    instagram_simulator_env,
):
    client, ids, install_ig_provider, _ = instagram_simulator_env
    store_id = str(ids["demo_store_id"])

    # Create a WhatsApp conversation first with a verified customer (+919876500888, name="Riya Verified")
    wa_start = client.post(
        "/api/v1/simulator/whatsapp/conversations",
        json={
            "store_id": store_id,
            "name": "Riya Verified",
            "phone": "+91 98765-00888",
        },
    )
    assert wa_start.status_code == 201
    wa_conv_id = wa_start.json()["conversation"]["id"]
    wa_cust_id = wa_start.json()["conversation"]["customer"]["id"]

    # Starting an Instagram conversation with the same normalized phone reuses that customer
    # and does NOT overwrite her verified name with unverified input
    ig_reuse_exact = client.post(
        "/api/v1/simulator/instagram/conversations",
        json={
            "store_id": store_id,
            "instagram_handle": "@riya.verified",
            "name": "Unverified Alias",
            "phone": "+91 (98765) 00888",
        },
    )
    assert ig_reuse_exact.status_code == 201
    ig_cust = ig_reuse_exact.json()["conversation"]["customer"]
    ig_conv_1 = ig_reuse_exact.json()["conversation"]["id"]
    assert ig_cust["id"] == wa_cust_id
    assert ig_cust["name"] == "Riya Verified"
    assert ig_cust["instagram_id"] == "riya.verified"

    # Same name ("Riya Verified") with a different Instagram handle does NOT merge customers
    ig_same_name = client.post(
        "/api/v1/simulator/instagram/conversations",
        json={
            "store_id": store_id,
            "instagram_handle": "@riya.other",
            "name": "Riya Verified",
        },
    )
    assert ig_same_name.status_code == 201
    ig_conv_2 = ig_same_name.json()["conversation"]["id"]
    assert ig_same_name.json()["conversation"]["customer"]["id"] != wa_cust_id

    # Buyer 2 cannot hijack Riya Verified's phone number during checkout (409 Conflict)
    hijack_resp = client.post(
        f"/api/v1/simulator/instagram/conversations/{ig_conv_2}/confirm-order",
        json={
            "store_id": store_id,
            "checkout_token": str(uuid.uuid4()),
            "product_id": str(ids["studs_id"]),
            "quantity": 1,
            "delivery_address": "Delhi",
            "phone": "+919876500888",
        },
    )
    assert hijack_resp.status_code == 409

    # Channel separation: WhatsApp list contains only WA thread; Instagram list contains only IG threads
    wa_list = client.get(f"/api/v1/simulator/whatsapp/conversations?store_id={store_id}")
    ig_list = client.get(f"/api/v1/simulator/instagram/conversations?store_id={store_id}")
    assert [c["id"] for c in wa_list.json()["conversations"]] == [wa_conv_id]
    ig_ids = {c["id"] for c in ig_list.json()["conversations"]}
    assert ig_ids == {ig_conv_1, ig_conv_2}
    assert wa_conv_id not in ig_ids

    # Cross-channel access rejected with 404
    assert (
        client.get(
            f"/api/v1/simulator/instagram/conversations/{wa_conv_id}?store_id={store_id}"
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/simulator/whatsapp/conversations/{ig_conv_1}?store_id={store_id}"
        ).status_code
        == 404
    )

    # Both channels create orders visible together in Seller Dashboard
    order_ig = client.post(
        f"/api/v1/simulator/instagram/conversations/{ig_conv_1}/confirm-order",
        json={
            "store_id": store_id,
            "checkout_token": str(uuid.uuid4()),
            "product_id": str(ids["drops_id"]),
            "quantity": 1,
            "delivery_address": "Mumbai",
        },
    )
    assert order_ig.status_code == 201
    order_wa = client.post(
        f"/api/v1/simulator/whatsapp/conversations/{wa_conv_id}/confirm-order",
        json={
            "store_id": store_id,
            "checkout_token": str(uuid.uuid4()),
            "product_id": str(ids["bangle_id"]),
            "quantity": 1,
            "delivery_address": "Mumbai",
        },
    )
    assert order_wa.status_code == 201

    all_orders = client.get(f"/api/v1/orders?store_id={store_id}")
    assert all_orders.status_code == 200
    assert all_orders.json()["total"] == 2

    # Customer privacy: Buyer 2 (@riya.other) cannot track Riya Verified's Instagram order
    install_ig_provider(
        FakeInstagramBuyerProvider(
            [AssistantProviderError("Gemini offline")]
        )
    )
    priv_resp = client.post(
        f"/api/v1/simulator/instagram/conversations/{ig_conv_2}/messages",
        json={
            "store_id": store_id,
            "message": f"Track {order_ig.json()['order']['order_number']}",
        },
    )
    assert priv_resp.status_code == 200
    assert "no order matching" in priv_resp.json()["appended_messages"][1]["body"].lower()

    # Store isolation: other_store_id rejected with 403
    assert (
        client.get(
            f"/api/v1/simulator/instagram/conversations?store_id={ids['other_store_id']}"
        ).status_code
        == 403
    )
