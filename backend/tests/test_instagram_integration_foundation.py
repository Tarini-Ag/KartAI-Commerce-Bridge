"""Unit tests for Phase 1 live Instagram integration foundation."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import uuid

import httpx
import pytest

from app.integrations import (
    DEFAULT_INSTAGRAM_API_TIMEOUT_SECONDS,
    DEFAULT_INSTAGRAM_GRAPH_API_VERSION,
    InstagramAPIError,
    InstagramAPITimeoutError,
    InstagramConfigurationError,
    InstagramIntegrationError,
    InstagramMessagingClient,
    InstagramSignatureError,
    get_instagram_readiness,
    get_instagram_settings,
    require_valid_meta_webhook_signature,
    verify_meta_webhook_signature,
)

_INSTAGRAM_ENV_KEYS = (
    "INSTAGRAM_WEBHOOK_ENABLED",
    "INSTAGRAM_GRAPH_API_VERSION",
    "INSTAGRAM_API_TIMEOUT_SECONDS",
    "INSTAGRAM_APP_SECRET",
    "INSTAGRAM_WEBHOOK_VERIFY_TOKEN",
    "INSTAGRAM_ACCESS_TOKEN",
    "INSTAGRAM_BUSINESS_ACCOUNT_ID",
    "INSTAGRAM_STORE_ID",
)


def _clear_instagram_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in _INSTAGRAM_ENV_KEYS:
        monkeypatch.setenv(key, "")


def test_instagram_config_missing_and_invalid_values_do_not_break_startup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_instagram_env(monkeypatch)

    settings = get_instagram_settings()
    readiness = get_instagram_readiness(settings)

    assert settings.webhook_enabled is False
    assert DEFAULT_INSTAGRAM_GRAPH_API_VERSION == "v27.0"
    assert settings.graph_api_version == DEFAULT_INSTAGRAM_GRAPH_API_VERSION
    assert settings.timeout_seconds == DEFAULT_INSTAGRAM_API_TIMEOUT_SECONDS
    assert readiness.enabled is False
    assert readiness.configured is False
    assert readiness.webhook_signature_ready is False
    assert readiness.webhook_verify_ready is False
    assert readiness.messaging_ready is False
    assert readiness.store_configured is False
    assert set(readiness.missing_fields) == {
        "INSTAGRAM_APP_SECRET",
        "INSTAGRAM_WEBHOOK_VERIFY_TOKEN",
        "INSTAGRAM_ACCESS_TOKEN",
        "INSTAGRAM_BUSINESS_ACCOUNT_ID",
        "INSTAGRAM_STORE_ID",
    }
    assert readiness.invalid_fields == []

    # Invalid UUID and invalid Graph version report safely without raising at startup
    monkeypatch.setenv("INSTAGRAM_STORE_ID", "not-a-valid-uuid")
    monkeypatch.setenv("INSTAGRAM_GRAPH_API_VERSION", "invalid-version")
    bad_settings = get_instagram_settings()
    bad_readiness = get_instagram_readiness(bad_settings)
    assert bad_readiness.configured is False
    assert "INSTAGRAM_STORE_ID" in bad_readiness.invalid_fields
    assert "INSTAGRAM_GRAPH_API_VERSION" in bad_readiness.invalid_fields


def test_instagram_config_valid_and_masks_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_instagram_env(monkeypatch)
    sample_store_id = str(uuid.uuid4())
    dummy_secret = "dummy-app-secret-do-not-expose-111"
    dummy_verify = "dummy-verify-token-do-not-expose-222"
    dummy_access = "EAA-dummy-suat-token-do-not-expose-333"

    monkeypatch.setenv("INSTAGRAM_WEBHOOK_ENABLED", "true")
    monkeypatch.setenv("INSTAGRAM_GRAPH_API_VERSION", "v27.0")
    monkeypatch.setenv("INSTAGRAM_APP_SECRET", dummy_secret)
    monkeypatch.setenv("INSTAGRAM_WEBHOOK_VERIFY_TOKEN", dummy_verify)
    monkeypatch.setenv("INSTAGRAM_ACCESS_TOKEN", dummy_access)
    monkeypatch.setenv("INSTAGRAM_BUSINESS_ACCOUNT_ID", "17841400000012345")
    monkeypatch.setenv("INSTAGRAM_STORE_ID", sample_store_id)

    settings = get_instagram_settings()
    readiness = get_instagram_readiness(settings)

    assert readiness.enabled is True
    assert readiness.configured is True
    assert readiness.webhook_signature_ready is True
    assert readiness.webhook_verify_ready is True
    assert readiness.messaging_ready is True
    assert readiness.store_configured is True
    assert readiness.graph_api_version == "v27.0"
    assert readiness.business_account_id == "17841400000012345"
    assert str(readiness.store_id) == sample_store_id
    assert readiness.missing_fields == []
    assert readiness.invalid_fields == []

    # Secrets must remain masked across string representations and readiness output
    serialized = " ".join(
        [
            repr(settings),
            str(settings),
            json.dumps(settings.model_dump(), default=str),
            readiness.model_dump_json(),
        ]
    )
    assert dummy_secret not in serialized
    assert dummy_verify not in serialized
    assert dummy_access not in serialized


def test_meta_webhook_hmac_sha256_signature_verification() -> None:
    app_secret = "dummy-meta-app-secret-xyz"
    raw_body = b'{"object":"instagram","entry":[{"id":"17841400000012345"}]}'
    digest = hmac.new(
        app_secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    valid_header = f"sha256={digest}"

    assert (
        verify_meta_webhook_signature(
            raw_body=raw_body,
            signature_header=valid_header,
            app_secret=app_secret,
        )
        is True
    )
    assert (
        verify_meta_webhook_signature(
            raw_body=raw_body,
            signature_header=f"sha256={digest.upper()}",
            app_secret=app_secret,
        )
        is True
    )
    require_valid_meta_webhook_signature(
        raw_body=raw_body,
        signature_header=valid_header,
        app_secret=app_secret,
    )

    # Tampered body, wrong secret, missing/malformed signatures must all return False
    assert (
        verify_meta_webhook_signature(
            raw_body=raw_body + b" ",
            signature_header=valid_header,
            app_secret=app_secret,
        )
        is False
    )
    assert (
        verify_meta_webhook_signature(
            raw_body=raw_body,
            signature_header=valid_header,
            app_secret="wrong-secret",
        )
        is False
    )
    for bad_header in (
        None,
        "",
        "   ",
        digest,
        f"sha1={digest}",
        "sha256=not-hex",
        "sha256=abcd",
        f"sha256={digest}00",
    ):
        assert (
            verify_meta_webhook_signature(
                raw_body=raw_body,
                signature_header=bad_header,
                app_secret=app_secret,
            )
            is False
        )
        with pytest.raises(InstagramSignatureError):
            require_valid_meta_webhook_signature(
                raw_body=raw_body,
                signature_header=bad_header,
                app_secret=app_secret,
            )

    # Missing app secret raises configuration error rather than silently accepting/failing open
    with pytest.raises(InstagramConfigurationError):
        verify_meta_webhook_signature(
            raw_body=raw_body,
            signature_header=valid_header,
            app_secret="",
        )


@pytest.mark.anyio
async def test_instagram_client_sends_reply_and_scrubs_errors_and_timeouts(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _clear_instagram_env(monkeypatch)
    dummy_access = "EAA-dummy-suat-secret-token-987654"
    monkeypatch.setenv("INSTAGRAM_GRAPH_API_VERSION", "v27.0")
    monkeypatch.setenv("INSTAGRAM_ACCESS_TOKEN", dummy_access)
    monkeypatch.setenv("INSTAGRAM_BUSINESS_ACCOUNT_ID", "17841400000012345")

    captured_requests: list[httpx.Request] = []

    def success_handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        return httpx.Response(
            200,
            json={
                "recipient_id": "9988776655",
                "message_id": "mid.instagram.reply.1",
            },
        )

    caplog.set_level(logging.INFO, logger="app.integrations.instagram_client")
    caplog.clear()

    client = InstagramMessagingClient(
        settings=get_instagram_settings(),
        transport=httpx.MockTransport(success_handler),
    )
    result = await client.send_text_message(
        recipient_igsid="9988776655",
        text="Here are our silver earrings under ₹500.",
    )

    assert result.recipient_id == "9988776655"
    assert result.message_id == "mid.instagram.reply.1"
    assert len(captured_requests) == 1
    sent_req = captured_requests[0]
    assert sent_req.method == "POST"
    assert (
        str(sent_req.url)
        == "https://graph.facebook.com/v27.0/17841400000012345/messages"
    )
    assert sent_req.headers["authorization"] == f"Bearer {dummy_access}"
    assert json.loads(sent_req.content.decode("utf-8")) == {
        "recipient": {"id": "9988776655"},
        "message": {"text": "Here are our silver earrings under ₹500."},
    }
    assert all(dummy_access not in rec.getMessage() for rec in caplog.records)

    # Non-2xx Meta API response must sanitize any reflected token in error & logs
    def error_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={
                "error": {
                    "message": f"Invalid OAuth access token Bearer {dummy_access}",
                    "type": "OAuthException",
                    "code": 190,
                    "error_subcode": 463,
                }
            },
        )

    caplog.clear()
    err_client = InstagramMessagingClient(
        settings=get_instagram_settings(),
        transport=httpx.MockTransport(error_handler),
    )
    with pytest.raises(InstagramAPIError) as api_exc:
        await err_client.send_text_message(
            recipient_igsid="9988776655",
            text="Checking order status.",
        )
    assert api_exc.value.status_code == 401
    assert api_exc.value.error_code == 190
    assert api_exc.value.error_type == "OAuthException"
    assert dummy_access not in str(api_exc.value)
    assert all(dummy_access not in rec.getMessage() for rec in caplog.records)

    # Timeout raises InstagramAPITimeoutError without leaking credentials
    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    caplog.clear()
    timeout_client = InstagramMessagingClient(
        settings=get_instagram_settings(),
        transport=httpx.MockTransport(timeout_handler),
    )
    with pytest.raises(InstagramAPITimeoutError) as timeout_exc:
        await timeout_client.send_text_message(
            recipient_igsid="9988776655",
            text="Order update?",
        )
    assert dummy_access not in str(timeout_exc.value)
    assert all(dummy_access not in rec.getMessage() for rec in caplog.records)

    # Missing credentials fail cleanly with InstagramConfigurationError
    _clear_instagram_env(monkeypatch)
    unconfigured = InstagramMessagingClient(settings=get_instagram_settings())
    with pytest.raises(InstagramConfigurationError):
        await unconfigured.send_text_message(
            recipient_igsid="9988776655",
            text="Hello",
        )

    # Blank or oversized text rejected before HTTP call
    monkeypatch.setenv("INSTAGRAM_ACCESS_TOKEN", dummy_access)
    monkeypatch.setenv("INSTAGRAM_BUSINESS_ACCOUNT_ID", "17841400000012345")
    with pytest.raises(InstagramIntegrationError):
        await client.send_text_message(recipient_igsid="9988776655", text="   ")
    with pytest.raises(InstagramIntegrationError):
        await client.send_text_message(recipient_igsid="9988776655", text="x" * 1001)


@pytest.mark.anyio
async def test_instagram_client_uses_explicit_account_id_and_rejects_me_alias(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_instagram_env(monkeypatch)
    dummy_suat = "EAA-dummy-suat-explicit-id-test"
    explicit_ig_account_id = "17841400000099999"
    monkeypatch.setenv("INSTAGRAM_ACCESS_TOKEN", dummy_suat)
    monkeypatch.setenv("INSTAGRAM_BUSINESS_ACCOUNT_ID", explicit_ig_account_id)

    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        return httpx.Response(
            200,
            json={"recipient_id": "1122334455", "message_id": "mid.explicit.1"},
        )

    client = InstagramMessagingClient(
        settings=get_instagram_settings(),
        transport=httpx.MockTransport(handler),
    )
    result = await client.send_text_message(
        recipient_igsid="1122334455",
        text="Explicit IG account ID check.",
    )

    assert result.message_id == "mid.explicit.1"
    assert seen_urls == [
        f"https://graph.facebook.com/{DEFAULT_INSTAGRAM_GRAPH_API_VERSION}/{explicit_ig_account_id}/messages"
    ]
    assert "/me/messages" not in seen_urls[0]

    monkeypatch.setenv("INSTAGRAM_BUSINESS_ACCOUNT_ID", "me")
    me_client = InstagramMessagingClient(
        settings=get_instagram_settings(),
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(InstagramConfigurationError):
        await me_client.send_text_message(
            recipient_igsid="1122334455",
            text="Should fail when using /me alias with SUAT.",
        )
