"""Tests for Phase 3 live Instagram DM commerce integration."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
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
from app.assistant.providers.base import ProviderToolCall, ProviderTurnResult
from app.assistant.registry import ToolDefinition
from app.db import SessionLocal
from app.integrations import (
    MAX_INSTAGRAM_TEXT_BYTES,
    InstagramIncomingMessageEvent,
    InstagramIntegrationError,
    InstagramMessagingClient,
    get_instagram_readiness,
    get_instagram_settings,
    process_single_instagram_event,
    truncate_utf8_text,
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

_DUMMY_APP_SECRET = "dummy-live-app-secret-never-log-001"
_DUMMY_VERIFY_TOKEN = "dummy-live-verify-token-never-log-002"
_DUMMY_ACCESS_TOKEN = "EAA-dummy-live-suat-never-log-003"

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


class FakeLiveInstagramProvider:
    """Deterministic async AssistantProvider for live Instagram DM tests."""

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
            raise AssertionError("FakeLiveInstagramProvider script exhausted.")
        nxt = self._script.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


def _sign_body(raw_body: bytes, secret: str = _DUMMY_APP_SECRET) -> str:
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def _build_dm_webhook_payload(
    *,
    account_id: str,
    sender_id: str,
    message_id: str,
    text: str | None = None,
    has_attachments: bool = False,
    is_echo: bool = False,
    extra_top_level: dict[str, Any] | None = None,
) -> dict[str, Any]:
    message_obj: dict[str, Any] = {"mid": message_id}
    if text is not None:
        message_obj["text"] = text
    if has_attachments:
        message_obj["attachments"] = [
            {"type": "image", "payload": {"url": "https://example.invalid/img.jpg"}}
        ]
    if is_echo:
        message_obj["is_echo"] = True

    payload: dict[str, Any] = {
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
                        "message": message_obj,
                    }
                ],
            }
        ],
    }
    if extra_top_level:
        payload.update(extra_top_level)
    return payload


def _assert_logs_clean(
    caplog: pytest.LogCaptureFixture,
    *,
    forbidden_values: tuple[str, ...] = (),
) -> None:
    all_forbidden = (
        _DUMMY_APP_SECRET,
        _DUMMY_VERIFY_TOKEN,
        _DUMMY_ACCESS_TOKEN,
        *forbidden_values,
    )
    log_text = "\n".join(rec.getMessage() for rec in caplog.records)
    for item in all_forbidden:
        if item:
            assert item not in log_text


@pytest.fixture()
def live_instagram_env(monkeypatch: pytest.MonkeyPatch):
    """Create isolated store, unrelated other store, catalog items, and dependency hooks."""
    suffix = uuid.uuid4().hex[:8]
    account_id = f"17841499{uuid.uuid4().int % 10000000:07d}"

    with SessionLocal() as db:
        seller = Seller(
            name=f"IG Live Seller {suffix}",
            email=f"ig-live-seller-{suffix}@example.com",
            phone="+919800000401",
            status="active",
        )
        db.add(seller)
        db.flush()

        store = Store(
            seller_id=seller.id,
            name=f"Tanu Studio {suffix}",
            slug=f"tanu-studio-{suffix}",
            default_currency="INR",
            timezone="Asia/Kolkata",
        )
        other_store = Store(
            seller_id=seller.id,
            name=f"Other Store {suffix}",
            slug=f"other-store-{suffix}",
            default_currency="INR",
            timezone="Asia/Kolkata",
        )
        db.add_all([store, other_store])
        db.flush()

        earrings = Product(
            store_id=store.id,
            sku=f"IG-SIL-{suffix}",
            name="Silver Stud Earrings",
            category="Earrings",
            price=Decimal("350.00"),
            currency="INR",
            is_active=True,
        )
        bangle = Product(
            store_id=store.id,
            sku=f"IG-BNG-{suffix}",
            name="Gold Plated Bangle",
            category="Bangles",
            price=Decimal("1250.00"),
            currency="INR",
            is_active=True,
        )
        other_product = Product(
            store_id=other_store.id,
            sku=f"IG-OTH-{suffix}",
            name="Secret Other Store Ring",
            category="Rings",
            price=Decimal("200.00"),
            currency="INR",
            is_active=True,
        )
        db.add_all([earrings, bangle, other_product])
        db.flush()

        db.add_all(
            [
                Inventory(
                    store_id=store.id,
                    product_id=earrings.id,
                    available_quantity=15,
                    low_stock_threshold=3,
                ),
                Inventory(
                    store_id=store.id,
                    product_id=bangle.id,
                    available_quantity=2,
                    low_stock_threshold=3,
                ),
                Inventory(
                    store_id=other_store.id,
                    product_id=other_product.id,
                    available_quantity=20,
                    low_stock_threshold=2,
                ),
            ]
        )
        db.commit()

        env_info = {
            "seller_id": seller.id,
            "store_id": store.id,
            "store_name": store.name,
            "other_store_id": other_store.id,
            "account_id": account_id,
            "earrings_id": earrings.id,
            "bangle_id": bangle.id,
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

    sent_calls: list[dict[str, Any]] = []

    def install_hooks(
        *,
        provider: FakeLiveInstagramProvider | None = None,
        transport_handler: Any = None,
    ) -> None:
        if provider is not None:
            app.dependency_overrides[get_instagram_assistant_provider_override] = (
                lambda: provider
            )

        def default_handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8"))
            sent_calls.append(
                {
                    "url": str(request.url),
                    "authorization": request.headers.get("authorization"),
                    "body": body,
                }
            )
            return httpx.Response(
                200,
                json={
                    "recipient_id": body["recipient"]["id"],
                    "message_id": f"mid.reply.{len(sent_calls)}",
                },
            )

        active_handler = transport_handler or default_handler

        app.dependency_overrides[get_instagram_session_factory] = lambda: SessionLocal
        app.dependency_overrides[get_instagram_messaging_client_factory] = lambda: (
            lambda settings: InstagramMessagingClient(
                settings=settings,
                transport=httpx.MockTransport(active_handler),
            )
        )

    install_hooks()

    try:
        with TestClient(app) as client:
            yield client, env_info, sent_calls, install_hooks
    finally:
        app.dependency_overrides.pop(get_instagram_assistant_provider_override, None)
        app.dependency_overrides.pop(get_instagram_messaging_client_factory, None)
        app.dependency_overrides.pop(get_instagram_session_factory, None)
        reset_instagram_webhook_deduplicator()

        with SessionLocal() as cleanup_db:
            store_ids = [env_info["store_id"], env_info["other_store_id"]]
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


def test_incoming_dm_persists_records_runs_assistant_and_sends_reply(
    live_instagram_env,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client, env_info, sent_calls, install_hooks = live_instagram_env
    buyer_igsid = "998877665544"
    buyer_text = "Show me silver earrings under 500"

    provider = FakeLiveInstagramProvider(
        script=[
            ProviderTurnResult(
                response_id="resp_1",
                output_text=None,
                tool_calls=[
                    ProviderToolCall(
                        call_id="call_1",
                        name="search_products",
                        arguments_json=json.dumps({"query": "Silver", "max_price": 500}),
                    )
                ],
            ),
            ProviderTurnResult(
                response_id="resp_2",
                output_text=(
                    "We have Silver Stud Earrings at ₹350 (15 in stock). "
                    "Visit our storefront to place your order!"
                ),
            ),
        ]
    )
    install_hooks(provider=provider)
    caplog.set_level(logging.INFO)
    caplog.clear()

    # Include spoofed store_id in payload; server must ignore it and use INSTAGRAM_STORE_ID.
    payload = _build_dm_webhook_payload(
        account_id=env_info["account_id"],
        sender_id=buyer_igsid,
        message_id="mid.live.search.1",
        text=buyer_text,
        extra_top_level={"store_id": str(env_info["other_store_id"])},
    )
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
    assert resp.json()["received_messages"] == 1

    # Mocked Meta Send API received the outbound reply using Unified Login endpoint
    assert len(sent_calls) == 1
    assert (
        sent_calls[0]["url"]
        == f"https://graph.facebook.com/v27.0/{env_info['account_id']}/messages"
    )
    assert sent_calls[0]["authorization"] == f"Bearer {_DUMMY_ACCESS_TOKEN}"
    assert sent_calls[0]["body"]["recipient"]["id"] == buyer_igsid
    assert "Silver Stud Earrings" in sent_calls[0]["body"]["message"]["text"]

    # DB persistence verified under authoritative store_id with isolated identities
    with SessionLocal() as db:
        channel = db.scalar(
            select(Channel).where(
                Channel.store_id == env_info["store_id"],
                Channel.provider == "instagram",
                Channel.external_account_id == env_info["account_id"],
            )
        )
        assert channel is not None

        customer = db.scalar(
            select(Customer).where(
                Customer.store_id == env_info["store_id"],
                Customer.instagram_id == f"igsid:{buyer_igsid}",
            )
        )
        assert customer is not None
        assert customer.whatsapp_id is None

        conversation = db.scalar(
            select(Conversation).where(
                Conversation.store_id == env_info["store_id"],
                Conversation.channel_id == channel.id,
                Conversation.platform == "instagram",
                Conversation.external_thread_id == f"ig-live:{buyer_igsid}",
            )
        )
        assert conversation is not None

        messages = list(
            db.scalars(
                select(Message)
                .where(Message.conversation_id == conversation.id)
                .order_by(Message.sent_at.asc())
            ).all()
        )
        assert len(messages) == 2
        assert messages[0].direction == "inbound"
        assert messages[0].external_message_id == "mid.live.search.1"
        assert messages[0].body == buyer_text
        assert messages[1].direction == "outbound"
        assert messages[1].external_message_id == "mid.reply.1"
        assert messages[1].payload_json["delivery_status"] == "sent"
        assert messages[1].payload_json["assistant_mode"] == "llm"

        other_store_customers = list(
            db.scalars(
                select(Customer).where(Customer.store_id == env_info["other_store_id"])
            ).all()
        )
        assert other_store_customers == []

    _assert_logs_clean(
        caplog,
        forbidden_values=(buyer_igsid, buyer_text, "mid.live.search.1"),
    )


def test_deterministic_fallback_handles_product_stock_checkout_redirect_and_attachments(
    live_instagram_env,
) -> None:
    client, env_info, sent_calls, install_hooks = live_instagram_env
    buyer_igsid = "887766554433"

    # LLM timeout triggers deterministic DB fallback for catalog & stock enquiries
    timeout_provider = FakeLiveInstagramProvider(
        script=[
            AssistantProviderTimeoutError("timed out"),
            AssistantProviderTimeoutError("timed out"),
        ]
    )
    install_hooks(provider=timeout_provider)

    # 1. Product search & stock reply
    search_payload = _build_dm_webhook_payload(
        account_id=env_info["account_id"],
        sender_id=buyer_igsid,
        message_id="mid.live.fallback.1",
        text="Do you have earrings under 500 in stock?",
    )
    raw1 = json.dumps(search_payload).encode("utf-8")
    r1 = client.post(
        WEBHOOK_URL,
        content=raw1,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_body(raw1),
        },
    )
    assert r1.status_code == 200
    assert len(sent_calls) == 1
    reply1 = sent_calls[0]["body"]["message"]["text"]
    assert "Silver Stud Earrings" in reply1
    assert "15 available" in reply1
    assert "storefront" in reply1.lower()
    assert "Secret Other Store Ring" not in reply1

    # 2. Explicit checkout / order placement directs to storefront without placing order
    checkout_payload = _build_dm_webhook_payload(
        account_id=env_info["account_id"],
        sender_id=buyer_igsid,
        message_id="mid.live.fallback.2",
        text="How do I checkout and place an order?",
    )
    raw2 = json.dumps(checkout_payload).encode("utf-8")
    r2 = client.post(
        WEBHOOK_URL,
        content=raw2,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_body(raw2),
        },
    )
    assert r2.status_code == 200
    assert len(sent_calls) == 2
    assert "storefront" in sent_calls[1]["body"]["message"]["text"].lower()

    # 3. Attachment-only message sends helpful plain-text guidance without hitting LLM
    attach_payload = _build_dm_webhook_payload(
        account_id=env_info["account_id"],
        sender_id=buyer_igsid,
        message_id="mid.live.attach.1",
        text=None,
        has_attachments=True,
    )
    raw3 = json.dumps(attach_payload).encode("utf-8")
    r3 = client.post(
        WEBHOOK_URL,
        content=raw3,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_body(raw3),
        },
    )
    assert r3.status_code == 200
    assert len(sent_calls) == 3
    assert "text messages" in sent_calls[2]["body"]["message"]["text"].lower()

    with SessionLocal() as db:
        orders = list(
            db.scalars(select(Order).where(Order.store_id == env_info["store_id"])).all()
        )
        assert orders == []


def test_order_tracking_and_customer_isolation(
    live_instagram_env,
) -> None:
    client, env_info, sent_calls, install_hooks = live_instagram_env
    buyer_igsid = "776655443322"
    other_igsid = "665544332211"

    # Seed:
    # - WhatsApp customer with same store
    # - Instagram simulator customer (handle without igsid: prefix)
    # - Target live IG customer + real order
    # - Another buyer's order (must remain isolated)
    with SessionLocal() as db:
        wa_customer = Customer(
            store_id=env_info["store_id"],
            name="WhatsApp Buyer",
            phone="+919911223344",
            whatsapp_id="919911223344",
        )
        sim_customer = Customer(
            store_id=env_info["store_id"],
            name="@sim_handle",
            instagram_id="sim_handle",
        )
        live_customer = Customer(
            store_id=env_info["store_id"],
            name="Instagram Buyer 3322",
            instagram_id=f"igsid:{buyer_igsid}",
        )
        other_buyer = Customer(
            store_id=env_info["store_id"],
            name="Instagram Buyer 2211",
            instagram_id=f"igsid:{other_igsid}",
        )
        db.add_all([wa_customer, sim_customer, live_customer, other_buyer])
        db.flush()

        own_order = Order(
            store_id=env_info["store_id"],
            customer_id=live_customer.id,
            order_number="ORD-IGLIVE-101",
            status="confirmed",
            total_amount=Decimal("350.00"),
            currency="INR",
        )
        other_order = Order(
            store_id=env_info["store_id"],
            customer_id=other_buyer.id,
            order_number="ORD-IGLIVE-999",
            status="paid",
            total_amount=Decimal("1250.00"),
            currency="INR",
        )
        db.add_all([own_order, other_order])
        db.flush()
        db.add_all(
            [
                OrderItem(
                    store_id=env_info["store_id"],
                    order_id=own_order.id,
                    product_id=env_info["earrings_id"],
                    product_name="Silver Stud Earrings",
                    sku="IG-SIL-TRACK",
                    unit_price=Decimal("350.00"),
                    quantity=1,
                    line_total=Decimal("350.00"),
                ),
                OrderItem(
                    store_id=env_info["store_id"],
                    order_id=other_order.id,
                    product_id=env_info["bangle_id"],
                    product_name="Gold Plated Bangle",
                    sku="IG-BNG-TRACK",
                    unit_price=Decimal("1250.00"),
                    quantity=1,
                    line_total=Decimal("1250.00"),
                ),
            ]
        )
        db.commit()

    install_hooks(
        provider=FakeLiveInstagramProvider(
            script=[
                AssistantProviderTimeoutError("fallback"),
                AssistantProviderTimeoutError("fallback"),
            ]
        )
    )

    # Buyer tracks their own order
    own_payload = _build_dm_webhook_payload(
        account_id=env_info["account_id"],
        sender_id=buyer_igsid,
        message_id="mid.live.track.1",
        text="Where is my order?",
    )
    raw1 = json.dumps(own_payload).encode("utf-8")
    r1 = client.post(
        WEBHOOK_URL,
        content=raw1,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_body(raw1),
        },
    )
    assert r1.status_code == 200
    assert len(sent_calls) == 1
    assert "ORD-IGLIVE-101" in sent_calls[0]["body"]["message"]["text"]
    assert "Confirmed" in sent_calls[0]["body"]["message"]["text"]

    # Buyer cannot inspect another customer's order number
    cross_payload = _build_dm_webhook_payload(
        account_id=env_info["account_id"],
        sender_id=buyer_igsid,
        message_id="mid.live.track.2",
        text="Track ORD-IGLIVE-999",
    )
    raw2 = json.dumps(cross_payload).encode("utf-8")
    r2 = client.post(
        WEBHOOK_URL,
        content=raw2,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_body(raw2),
        },
    )
    assert r2.status_code == 200
    assert len(sent_calls) == 2
    assert "No order matching '#ORD-IGLIVE-999'" in sent_calls[1]["body"]["message"]["text"]


@pytest.mark.anyio
async def test_db_level_duplicate_message_and_account_validation(
    live_instagram_env,
) -> None:
    _, env_info, sent_calls, _ = live_instagram_env
    settings = get_instagram_settings()

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        sent_calls.append(body)
        return httpx.Response(
            200,
            json={"recipient_id": body["recipient"]["id"], "message_id": "mid.dup.reply"},
        )

    mock_client = InstagramMessagingClient(
        settings=settings,
        transport=httpx.MockTransport(handler),
    )
    provider = FakeLiveInstagramProvider(
        script=[ProviderTurnResult(response_id="resp_dup", output_text="Hello from store!")]
    )

    # 1. Invalid account ID is ignored cleanly
    mismatched_event = InstagramIncomingMessageEvent(
        entry_id="17841400000000000",
        sender_id="5544332211",
        recipient_id="17841400000000000",
        message_id="mid.mismatch.1",
        timestamp=1764400001000,
        text="Hello",
    )
    with SessionLocal() as db:
        mismatch_outcome = await process_single_instagram_event(
            db=db,
            event=mismatched_event,
            settings=settings,
            messaging_client=mock_client,
            provider_override=provider,
        )
    assert mismatch_outcome.status == "account_mismatch"
    assert sent_calls == []

    # 2. First delivery succeeds; second delivery with same external_message_id hits DB unique index
    valid_event = InstagramIncomingMessageEvent(
        entry_id=env_info["account_id"],
        sender_id="5544332211",
        recipient_id=env_info["account_id"],
        message_id="mid.db.dedup.1",
        timestamp=1764400002000,
        text="Hi!",
    )
    with SessionLocal() as db1:
        first_outcome = await process_single_instagram_event(
            db=db1,
            event=valid_event,
            settings=settings,
            messaging_client=mock_client,
            provider_override=provider,
        )
    with SessionLocal() as db2:
        second_outcome = await process_single_instagram_event(
            db=db2,
            event=valid_event,
            settings=settings,
            messaging_client=mock_client,
            provider_override=provider,
        )

    assert first_outcome.status == "replied"
    assert second_outcome.status == "duplicate_skipped"
    assert len(sent_calls) == 1


def test_auto_reply_disabled_and_ignored_events_do_not_reply(
    live_instagram_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, env_info, sent_calls, _ = live_instagram_env

    # Echo and non-message events do not trigger replies even when auto-reply is enabled
    echo_payload = _build_dm_webhook_payload(
        account_id=env_info["account_id"],
        sender_id=env_info["account_id"],
        message_id="mid.echo.1",
        text="Outbound echo",
        is_echo=True,
    )
    raw_echo = json.dumps(echo_payload).encode("utf-8")
    r_echo = client.post(
        WEBHOOK_URL,
        content=raw_echo,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_body(raw_echo),
        },
    )
    assert r_echo.status_code == 200
    assert r_echo.json()["ignored_echoes"] == 1
    assert sent_calls == []

    # Auto-reply disabled accepts webhook ACK cleanly without DB writes or Meta API replies
    monkeypatch.setenv("INSTAGRAM_AUTO_REPLY_ENABLED", "false")
    readiness = get_instagram_readiness()
    assert readiness.enabled is True
    assert readiness.auto_reply_enabled is False
    assert readiness.auto_reply_ready is False

    dm_payload = _build_dm_webhook_payload(
        account_id=env_info["account_id"],
        sender_id="4433221100",
        message_id="mid.disabled.1",
        text="Show me products",
    )
    raw_dm = json.dumps(dm_payload).encode("utf-8")
    r_dm = client.post(
        WEBHOOK_URL,
        content=raw_dm,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_body(raw_dm),
        },
    )
    assert r_dm.status_code == 200
    assert r_dm.json()["received_messages"] == 1
    assert sent_calls == []

    with SessionLocal() as db:
        convs = list(
            db.scalars(
                select(Conversation).where(Conversation.store_id == env_info["store_id"])
            ).all()
        )
        assert convs == []


@pytest.mark.anyio
async def test_utf8_byte_limits_and_send_failure_recording(
    live_instagram_env,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client, env_info, _, install_hooks = live_instagram_env

    # Multi-byte UTF-8 check: "₹" is 3 bytes in UTF-8; 334 chars = 1002 bytes > 1000
    oversized_utf8 = "₹" * 334
    truncated = truncate_utf8_text(oversized_utf8, max_bytes=MAX_INSTAGRAM_TEXT_BYTES)
    assert len(truncated.encode("utf-8")) <= MAX_INSTAGRAM_TEXT_BYTES
    assert truncated.endswith("...")

    # Direct client rejects >1000 UTF-8 bytes even when char length <= 1000
    ig_client = InstagramMessagingClient(settings=get_instagram_settings())
    with pytest.raises(InstagramIntegrationError):
        await ig_client.send_text_message(
            recipient_igsid="1122334455",
            text=oversized_utf8,
        )

    # Oversized LLM response gets truncated to <= 1000 UTF-8 bytes & API failure still ACKs 200
    captured_bytes: list[int] = []

    def failing_meta_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_bytes.append(len(body["message"]["text"].encode("utf-8")))
        return httpx.Response(
            500,
            json={
                "error": {
                    "message": f"Upstream outage Bearer {_DUMMY_ACCESS_TOKEN}",
                    "type": "OAuthException",
                    "code": 2,
                }
            },
        )

    install_hooks(
        provider=FakeLiveInstagramProvider(
            script=[ProviderTurnResult(response_id="resp_long", output_text="₹" * 400)]
        ),
        transport_handler=failing_meta_handler,
    )
    caplog.set_level(logging.INFO)
    caplog.clear()

    payload = _build_dm_webhook_payload(
        account_id=env_info["account_id"],
        sender_id="3322110099",
        message_id="mid.fail.1",
        text="Hello",
    )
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
    assert len(captured_bytes) == 1
    assert captured_bytes[0] <= MAX_INSTAGRAM_TEXT_BYTES

    with SessionLocal() as db:
        outbound = db.scalar(
            select(Message).where(
                Message.store_id == env_info["store_id"],
                Message.direction == "outbound",
            )
        )
        assert outbound is not None
        assert outbound.payload_json["delivery_status"] == "failed"
        assert outbound.payload_json["delivery_meta"]["error_type"] == "InstagramAPIError"
        assert _DUMMY_ACCESS_TOKEN not in json.dumps(outbound.payload_json)

    _assert_logs_clean(caplog, forbidden_values=("3322110099",))
