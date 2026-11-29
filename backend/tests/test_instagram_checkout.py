"""Tests for minimal Instagram DM multi-turn checkout flow reusing storefront/order logic."""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.api.v1.instagram_webhook import (
    get_instagram_assistant_provider_override,
    get_instagram_messaging_client_factory,
    get_instagram_session_factory,
    reset_instagram_webhook_deduplicator,
)
from app.assistant.permissions import AssistantProviderTimeoutError
from app.db import SessionLocal
from app.integrations import (
    InstagramIncomingMessageEvent,
    InstagramMessagingClient,
    get_instagram_settings,
    process_single_instagram_event,
)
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

WEBHOOK_URL = "/api/v1/integrations/instagram/webhook"
ORDERS_URL = "/api/v1/orders"

_DUMMY_APP_SECRET = "dummy-checkout-app-secret-001"
_DUMMY_VERIFY_TOKEN = "dummy-checkout-verify-token-002"
_DUMMY_ACCESS_TOKEN = "EAA-dummy-checkout-suat-003"

_INSTAGRAM_ENV_KEYS = (
    "INSTAGRAM_WEBHOOK_ENABLED",
    "INSTAGRAM_AUTO_REPLY_ENABLED",
    "INSTAGRAM_GRAPH_API_VERSION",
    "INSTAGRAM_API_TIMEOUT_SECONDS",
    "INSTAGRAM_APP_SECRET",
    "INSTAGRAM_WEBHOOK_VERIFY_TOKEN",
    "INSTAGRAM_ACCESS_TOKEN",
    "INSTAGRAM_BUSINESS_ACCOUNT_ID",
    "INSTAGRAM_STORE_ID",
)


class _TimeoutFallbackProvider:
    """Force deterministic commerce flow/fallback for non-LLM checkout tests."""

    @property
    def provider_name(self) -> str:
        return "gemini"

    @property
    def model_name(self) -> str:
        return "mock-gemini-flash"

    async def generate_turn(self, **_: Any) -> Any:
        raise AssistantProviderTimeoutError("Simulated provider timeout")


def _sign_body(raw_body: bytes, secret: str = _DUMMY_APP_SECRET) -> str:
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def _send_ig_dm(
    client: TestClient,
    *,
    account_id: str,
    sender_id: str,
    message_id: str,
    text: str,
) -> None:
    payload = {
        "object": "instagram",
        "entry": [
            {
                "id": account_id,
                "time": 1764400000000,
                "messaging": [
                    {
                        "sender": {"id": sender_id},
                        "recipient": {"id": account_id},
                        "timestamp": 1764400000123,
                        "message": {"mid": message_id, "text": text},
                    }
                ],
            }
        ],
    }
    raw = json.dumps(payload).encode("utf-8")
    resp = client.post(
        WEBHOOK_URL,
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_body(raw),
        },
    )
    assert resp.status_code == 200


@pytest.fixture()
def ig_checkout_env(monkeypatch: pytest.MonkeyPatch):
    """Create isolated store with handcrafted leather juttis, earrings, and mocked Meta transport."""
    suffix = uuid.uuid4().hex[:8]
    account_id = f"17841488{uuid.uuid4().int % 10000000:07d}"

    with SessionLocal() as db:
        seller = Seller(
            name=f"Checkout Seller {suffix}",
            email=f"ig-checkout-seller-{suffix}@example.com",
            phone="+919800000501",
            status="active",
        )
        db.add(seller)
        db.flush()

        store = Store(
            seller_id=seller.id,
            name=f"Jaipur Craft {suffix}",
            slug=f"jaipur-craft-{suffix}",
            default_currency="INR",
            timezone="Asia/Kolkata",
        )
        db.add(store)
        db.flush()

        juttis = Product(
            store_id=store.id,
            sku=f"JUTTI-{suffix}",
            name="Handcrafted Leather Juttis",
            category="Footwear",
            price=Decimal("850.00"),
            currency="INR",
            is_active=True,
        )
        earrings = Product(
            store_id=store.id,
            sku=f"EAR-{suffix}",
            name="Silver Stud Earrings",
            category="Earrings",
            price=Decimal("350.00"),
            currency="INR",
            is_active=True,
        )
        db.add_all([juttis, earrings])
        db.flush()

        db.add_all(
            [
                Inventory(
                    store_id=store.id,
                    product_id=juttis.id,
                    available_quantity=5,
                    low_stock_threshold=2,
                ),
                Inventory(
                    store_id=store.id,
                    product_id=earrings.id,
                    available_quantity=10,
                    low_stock_threshold=2,
                ),
            ]
        )
        db.commit()

        env_info = {
            "seller_id": seller.id,
            "store_id": store.id,
            "store_name": store.name,
            "account_id": account_id,
            "juttis_id": juttis.id,
            "earrings_id": earrings.id,
        }

    for key in _INSTAGRAM_ENV_KEYS:
        monkeypatch.setenv(key, "")
    monkeypatch.setenv("INSTAGRAM_WEBHOOK_ENABLED", "true")
    monkeypatch.setenv("INSTAGRAM_AUTO_REPLY_ENABLED", "true")
    monkeypatch.setenv("INSTAGRAM_GRAPH_API_VERSION", "v27.0")
    monkeypatch.setenv("INSTAGRAM_APP_SECRET", _DUMMY_APP_SECRET)
    monkeypatch.setenv("INSTAGRAM_WEBHOOK_VERIFY_TOKEN", _DUMMY_VERIFY_TOKEN)
    monkeypatch.setenv("INSTAGRAM_ACCESS_TOKEN", _DUMMY_ACCESS_TOKEN)
    monkeypatch.setenv("INSTAGRAM_BUSINESS_ACCOUNT_ID", account_id)
    monkeypatch.setenv("INSTAGRAM_STORE_ID", str(env_info["store_id"]))
    reset_instagram_webhook_deduplicator()

    sent_replies: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        sent_replies.append(body["message"]["text"])
        return httpx.Response(
            200,
            json={
                "recipient_id": body["recipient"]["id"],
                "message_id": f"mid.chk.reply.{len(sent_replies)}",
            },
        )

    app.dependency_overrides[get_instagram_assistant_provider_override] = (
        lambda: _TimeoutFallbackProvider()
    )
    app.dependency_overrides[get_instagram_session_factory] = lambda: SessionLocal
    app.dependency_overrides[get_instagram_messaging_client_factory] = lambda: (
        lambda settings: InstagramMessagingClient(
            settings=settings,
            transport=httpx.MockTransport(handler),
        )
    )

    try:
        with TestClient(app) as client:
            yield client, env_info, sent_replies
    finally:
        app.dependency_overrides.pop(get_instagram_assistant_provider_override, None)
        app.dependency_overrides.pop(get_instagram_messaging_client_factory, None)
        app.dependency_overrides.pop(get_instagram_session_factory, None)
        reset_instagram_webhook_deduplicator()

        with SessionLocal() as cleanup_db:
            store_ids = [env_info["store_id"]]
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
            cleanup_db.execute(delete(Customer).where(Customer.store_id.in_(store_ids)))
            cleanup_db.execute(delete(Channel).where(Channel.store_id.in_(store_ids)))
            cleanup_db.execute(delete(Inventory).where(Inventory.store_id.in_(store_ids)))
            cleanup_db.execute(delete(Product).where(Product.store_id.in_(store_ids)))
            cleanup_db.execute(delete(Store).where(Store.id.in_(store_ids)))
            cleanup_db.execute(delete(Seller).where(Seller.id == env_info["seller_id"]))
            cleanup_db.commit()


def test_full_instagram_dm_checkout_appears_in_seller_orders_and_deducts_stock(
    ig_checkout_env,
) -> None:
    client, env_info, sent_replies = ig_checkout_env
    buyer_igsid = "990011223344"

    # 1. Purchase intent -> product, qty, unit price, total, asks for name/phone/address
    _send_ig_dm(
        client,
        account_id=env_info["account_id"],
        sender_id=buyer_igsid,
        message_id="mid.chk.flow.1",
        text="I want 2 handcrafted leather juttis",
    )
    assert len(sent_replies) == 1
    assert "Handcrafted Leather Juttis × 2" in sent_replies[0]
    assert "₹850" in sent_replies[0]
    assert "₹1,700" in sent_replies[0]
    assert "full name, phone number, delivery address" in sent_replies[0]

    # 2. Buyer sends details -> displays Final Order Summary and asks for explicit confirmation
    _send_ig_dm(
        client,
        account_id=env_info["account_id"],
        sender_id=buyer_igsid,
        message_id="mid.chk.flow.2",
        text="Ananya Sharma, +919876543210, 42 MG Road, Indiranagar, Bengaluru 560001",
    )
    assert len(sent_replies) == 2
    assert "Final Order Summary:" in sent_replies[1]
    assert "Ananya Sharma" in sent_replies[1]
    assert "+919876543210" in sent_replies[1]
    assert "42 MG Road, Indiranagar, Bengaluru 560001" in sent_replies[1]
    assert "CONFIRM" in sent_replies[1]

    # Non-confirmation message must NOT place the order
    _send_ig_dm(
        client,
        account_id=env_info["account_id"],
        sender_id=buyer_igsid,
        message_id="mid.chk.flow.2b",
        text="Wait check summary",
    )
    assert len(sent_replies) == 3
    assert "Final Order Summary:" in sent_replies[2]

    with SessionLocal() as db:
        assert (
            db.scalar(select(Order).where(Order.store_id == env_info["store_id"]))
            is None
        )

    # 3. Explicit confirmation places the order via shared checkout logic
    _send_ig_dm(
        client,
        account_id=env_info["account_id"],
        sender_id=buyer_igsid,
        message_id="mid.chk.flow.3",
        text="CONFIRM",
    )
    assert len(sent_replies) == 4
    confirm_text = sent_replies[3]
    assert "Your order has been placed successfully!" in confirm_text
    assert "Order ID: #CHK-" in confirm_text
    assert "Handcrafted Leather Juttis × 2" in confirm_text
    assert "₹1,700" in confirm_text
    assert "Status: Pending" in confirm_text

    # Inventory deducted from 5 -> 3; order status is 'pending' (never 'paid')
    with SessionLocal() as db:
        inv = db.scalar(
            select(Inventory).where(
                Inventory.store_id == env_info["store_id"],
                Inventory.product_id == env_info["juttis_id"],
            )
        )
        assert inv is not None
        assert inv.available_quantity == 3

        order = db.scalar(select(Order).where(Order.store_id == env_info["store_id"]))
        assert order is not None
        assert order.status == "pending"
        assert order.total_amount == Decimal("1700.00")
        assert f"#{order.order_number}" in confirm_text

    # 4. Appears in existing Seller Dashboard Orders endpoint
    orders_resp = client.get(ORDERS_URL, params={"store_id": str(env_info["store_id"])})
    assert orders_resp.status_code == 200
    orders_data = orders_resp.json()
    assert orders_data["total"] == 1
    assert orders_data["items"][0]["order_number"] == order.order_number
    assert orders_data["items"][0]["status"] == "pending"
    assert orders_data["items"][0]["items"][0]["product_name"] == "Handcrafted Leather Juttis"
    assert orders_data["items"][0]["items"][0]["quantity"] == 2

    # 5. Buyer can immediately track their newly placed order via DM
    _send_ig_dm(
        client,
        account_id=env_info["account_id"],
        sender_id=buyer_igsid,
        message_id="mid.chk.flow.4",
        text="Where is my order?",
    )
    assert len(sent_replies) == 5
    assert order.order_number in sent_replies[4]
    assert "Pending" in sent_replies[4]


def test_instagram_dm_checkout_missing_details_validation_and_cancel(
    ig_checkout_env,
) -> None:
    client, env_info, sent_replies = ig_checkout_env
    buyer_igsid = "880011223344"

    _send_ig_dm(
        client,
        account_id=env_info["account_id"],
        sender_id=buyer_igsid,
        message_id="mid.miss.1",
        text="Buy 1 silver stud earrings",
    )
    assert len(sent_replies) == 1
    assert "Silver Stud Earrings × 1" in sent_replies[0]

    # Premature CONFIRM must not set buyer_name="CONFIRM" or place order
    _send_ig_dm(
        client,
        account_id=env_info["account_id"],
        sender_id=buyer_igsid,
        message_id="mid.miss.2",
        text="CONFIRM",
    )
    assert len(sent_replies) == 2
    assert "remaining order details" in sent_replies[1].lower()
    assert "full name, phone number, delivery address" in sent_replies[1]

    # Name only -> still asks for phone and address
    _send_ig_dm(
        client,
        account_id=env_info["account_id"],
        sender_id=buyer_igsid,
        message_id="mid.miss.3",
        text="Rohan Verma",
    )
    assert len(sent_replies) == 3
    assert "Name: Rohan Verma" in sent_replies[2]
    assert "phone number, delivery address" in sent_replies[2]

    # Invalid phone -> rejected with clear prompt
    _send_ig_dm(
        client,
        account_id=env_info["account_id"],
        sender_id=buyer_igsid,
        message_id="mid.miss.4",
        text="1234",
    )
    assert len(sent_replies) == 4
    assert "7 to 15 digits" in sent_replies[3]

    # Valid phone -> still asks for address
    _send_ig_dm(
        client,
        account_id=env_info["account_id"],
        sender_id=buyer_igsid,
        message_id="mid.miss.5",
        text="9811223344",
    )
    assert len(sent_replies) == 5
    assert "Phone: 9811223344" in sent_replies[4]
    assert "delivery address" in sent_replies[4]

    # Cancel aborts cleanly with zero orders placed
    _send_ig_dm(
        client,
        account_id=env_info["account_id"],
        sender_id=buyer_igsid,
        message_id="mid.miss.6",
        text="CANCEL",
    )
    assert len(sent_replies) == 6
    assert "cancelled" in sent_replies[5].lower()

    with SessionLocal() as db:
        assert (
            db.scalar(select(Order).where(Order.store_id == env_info["store_id"]))
            is None
        )


def test_instagram_dm_checkout_insufficient_stock_and_duplicate_confirm(
    ig_checkout_env,
) -> None:
    client, env_info, sent_replies = ig_checkout_env
    buyer_igsid = "770011223344"

    # 1. Requesting more than available stock (5) is blocked immediately
    _send_ig_dm(
        client,
        account_id=env_info["account_id"],
        sender_id=buyer_igsid,
        message_id="mid.stock.1",
        text="I want 10 handcrafted leather juttis",
    )
    assert len(sent_replies) == 1
    assert "Only 5 unit(s)" in sent_replies[0]

    # 2. Request valid qty (3), provide details, then stock drops before CONFIRM
    _send_ig_dm(
        client,
        account_id=env_info["account_id"],
        sender_id=buyer_igsid,
        message_id="mid.stock.2",
        text="I want 3 handcrafted leather juttis",
    )
    _send_ig_dm(
        client,
        account_id=env_info["account_id"],
        sender_id=buyer_igsid,
        message_id="mid.stock.3",
        text="Meera Nair, +919822334455, 18 Linking Road, Mumbai",
    )
    assert "Final Order Summary:" in sent_replies[-1]

    with SessionLocal() as db:
        inv = db.scalar(
            select(Inventory).where(
                Inventory.store_id == env_info["store_id"],
                Inventory.product_id == env_info["juttis_id"],
            )
        )
        assert inv is not None
        inv.available_quantity = 1
        db.commit()

    _send_ig_dm(
        client,
        account_id=env_info["account_id"],
        sender_id=buyer_igsid,
        message_id="mid.stock.4",
        text="YES",
    )
    assert "Insufficient stock" in sent_replies[-1]

    # 3. Valid order + duplicate retry of CONFIRM webhook creates only ONE order
    _send_ig_dm(
        client,
        account_id=env_info["account_id"],
        sender_id=buyer_igsid,
        message_id="mid.dup.1",
        text="I want 2 silver stud earrings",
    )
    _send_ig_dm(
        client,
        account_id=env_info["account_id"],
        sender_id=buyer_igsid,
        message_id="mid.dup.2",
        text="Meera Nair, +919822334455, 18 Linking Road, Mumbai",
    )
    assert "Final Order Summary:" in sent_replies[-1]

    replies_before_confirm = len(sent_replies)
    _send_ig_dm(
        client,
        account_id=env_info["account_id"],
        sender_id=buyer_igsid,
        message_id="mid.dup.confirm.1",
        text="CONFIRM",
    )
    assert len(sent_replies) == replies_before_confirm + 1
    assert "Your order has been placed successfully!" in sent_replies[-1]

    # Webhook retry with identical mid must be skipped cleanly without duplicate order
    _send_ig_dm(
        client,
        account_id=env_info["account_id"],
        sender_id=buyer_igsid,
        message_id="mid.dup.confirm.1",
        text="CONFIRM",
    )
    assert len(sent_replies) == replies_before_confirm + 1

    with SessionLocal() as db:
        orders = list(
            db.scalars(select(Order).where(Order.store_id == env_info["store_id"])).all()
        )
        assert len(orders) == 1
        ear_inv = db.scalar(
            select(Inventory).where(
                Inventory.store_id == env_info["store_id"],
                Inventory.product_id == env_info["earrings_id"],
            )
        )
        assert ear_inv is not None
        assert ear_inv.available_quantity == 8


@pytest.mark.anyio
async def test_db_level_duplicate_confirm_event_does_not_duplicate_order(
    ig_checkout_env,
) -> None:
    client, env_info, sent_replies = ig_checkout_env
    buyer_igsid = "660011223344"

    _send_ig_dm(
        client,
        account_id=env_info["account_id"],
        sender_id=buyer_igsid,
        message_id="mid.dbdup.1",
        text="I want 1 silver stud earrings",
    )
    _send_ig_dm(
        client,
        account_id=env_info["account_id"],
        sender_id=buyer_igsid,
        message_id="mid.dbdup.2",
        text="Kavya Iyer, +919833445566, 9 Park Street, Kolkata",
    )

    settings = get_instagram_settings()

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        sent_replies.append(body["message"]["text"])
        return httpx.Response(
            200,
            json={"recipient_id": body["recipient"]["id"], "message_id": "mid.dbdup.reply"},
        )

    mock_client = InstagramMessagingClient(
        settings=settings,
        transport=httpx.MockTransport(handler),
    )
    confirm_event = InstagramIncomingMessageEvent(
        entry_id=env_info["account_id"],
        sender_id=buyer_igsid,
        recipient_id=env_info["account_id"],
        message_id="mid.dbdup.confirm",
        timestamp=1764400009000,
        text="CONFIRM",
    )

    with SessionLocal() as db1:
        out1 = await process_single_instagram_event(
            db=db1,
            event=confirm_event,
            settings=settings,
            messaging_client=mock_client,
            provider_override=_TimeoutFallbackProvider(),
        )
    with SessionLocal() as db2:
        out2 = await process_single_instagram_event(
            db=db2,
            event=confirm_event,
            settings=settings,
            messaging_client=mock_client,
            provider_override=_TimeoutFallbackProvider(),
        )

    assert out1.status == "replied"
    assert out2.status == "duplicate_skipped"
    with SessionLocal() as db:
        orders = list(
            db.scalars(select(Order).where(Order.store_id == env_info["store_id"])).all()
        )
        assert len(orders) == 1
