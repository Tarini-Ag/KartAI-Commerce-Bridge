"""Tests for Phase 2 isolated Instagram webhook verification and event receiver."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.v1.instagram_webhook import reset_instagram_webhook_deduplicator
from app.integrations import parse_instagram_webhook_payload
from app.main import app

WEBHOOK_URL = "/api/v1/integrations/instagram/webhook"

_DUMMY_APP_SECRET = "dummy-meta-app-secret-do-not-leak-001"
_DUMMY_VERIFY_TOKEN = "dummy-meta-verify-token-do-not-leak-002"
_DUMMY_ACCESS_TOKEN = "EAA-dummy-suat-token-do-not-leak-003"
_DUMMY_IG_ACCOUNT_ID = "17841400000012345"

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


def _configure_webhook_env(
    monkeypatch: pytest.MonkeyPatch,
    *,
    enabled: bool = True,
    app_secret: str = _DUMMY_APP_SECRET,
    verify_token: str = _DUMMY_VERIFY_TOKEN,
) -> None:
    for key in _INSTAGRAM_ENV_KEYS:
        monkeypatch.setenv(key, "")
    monkeypatch.setenv("INSTAGRAM_WEBHOOK_ENABLED", "true" if enabled else "false")
    monkeypatch.setenv("INSTAGRAM_APP_SECRET", app_secret)
    monkeypatch.setenv("INSTAGRAM_WEBHOOK_VERIFY_TOKEN", verify_token)
    monkeypatch.setenv("INSTAGRAM_ACCESS_TOKEN", _DUMMY_ACCESS_TOKEN)
    monkeypatch.setenv("INSTAGRAM_BUSINESS_ACCOUNT_ID", _DUMMY_IG_ACCOUNT_ID)
    reset_instagram_webhook_deduplicator()


def _sign_body(raw_body: bytes, secret: str = _DUMMY_APP_SECRET) -> str:
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def _assert_no_sensitive_leaks(
    *,
    response_text: str,
    caplog: pytest.LogCaptureFixture,
    extra_sensitive: tuple[str, ...] = (),
) -> None:
    forbidden = (
        _DUMMY_APP_SECRET,
        _DUMMY_VERIFY_TOKEN,
        _DUMMY_ACCESS_TOKEN,
        *extra_sensitive,
    )
    log_text = "\n".join(record.getMessage() for record in caplog.records)
    for item in forbidden:
        if item:
            assert item not in response_text
            assert item not in log_text


def test_webhook_disabled_blocks_get_and_post(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_webhook_env(monkeypatch, enabled=False)
    client = TestClient(app)

    get_resp = client.get(
        WEBHOOK_URL,
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": _DUMMY_VERIFY_TOKEN,
            "hub.challenge": "987654321",
        },
    )
    assert get_resp.status_code == 404
    assert _DUMMY_VERIFY_TOKEN not in get_resp.text

    raw_body = json.dumps({"object": "instagram", "entry": []}).encode("utf-8")
    post_resp = client.post(
        WEBHOOK_URL,
        content=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_body(raw_body),
        },
    )
    assert post_resp.status_code == 404
    assert _DUMMY_APP_SECRET not in post_resp.text


def test_get_webhook_verification_cases_and_secret_safety(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _configure_webhook_env(monkeypatch, enabled=True)
    client = TestClient(app)
    caplog.set_level(logging.INFO, logger="app.api.v1.instagram_webhook")

    # 1. Valid GET verification returns hub.challenge as plain text
    caplog.clear()
    ok_resp = client.get(
        WEBHOOK_URL,
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": _DUMMY_VERIFY_TOKEN,
            "hub.challenge": "challenge-nonce-12345",
        },
    )
    assert ok_resp.status_code == 200
    assert ok_resp.headers["content-type"].startswith("text/plain")
    assert ok_resp.text == "challenge-nonce-12345"
    _assert_no_sensitive_leaks(response_text=ok_resp.text, caplog=caplog)

    # 2. Invalid verification token -> HTTP 403
    caplog.clear()
    bad_token_resp = client.get(
        WEBHOOK_URL,
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "wrong-verify-token",
            "hub.challenge": "challenge-nonce-12345",
        },
    )
    assert bad_token_resp.status_code == 403
    _assert_no_sensitive_leaks(
        response_text=bad_token_resp.text,
        caplog=caplog,
        extra_sensitive=("wrong-verify-token",),
    )

    # 3. Wrong verification mode -> HTTP 403
    caplog.clear()
    bad_mode_resp = client.get(
        WEBHOOK_URL,
        params={
            "hub.mode": "unsubscribe",
            "hub.verify_token": _DUMMY_VERIFY_TOKEN,
            "hub.challenge": "challenge-nonce-12345",
        },
    )
    assert bad_mode_resp.status_code == 403
    _assert_no_sensitive_leaks(response_text=bad_mode_resp.text, caplog=caplog)

    # 4. Missing verification parameters -> HTTP 403
    for missing_params in (
        {},
        {"hub.mode": "subscribe"},
        {"hub.mode": "subscribe", "hub.verify_token": _DUMMY_VERIFY_TOKEN},
        {"hub.mode": "subscribe", "hub.challenge": "abc"},
    ):
        missing_resp = client.get(WEBHOOK_URL, params=missing_params)
        assert missing_resp.status_code == 403
        _assert_no_sensitive_leaks(response_text=missing_resp.text, caplog=caplog)

    # 5. Missing configured verify token fails closed (never accepts empty token)
    _configure_webhook_env(monkeypatch, enabled=True, verify_token="")
    unconfigured_resp = client.get(
        WEBHOOK_URL,
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "",
            "hub.challenge": "abc",
        },
    )
    assert unconfigured_resp.status_code == 503


def test_post_webhook_signature_validation_and_malformed_json(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _configure_webhook_env(monkeypatch, enabled=True)
    client = TestClient(app)
    caplog.set_level(logging.INFO, logger="app.api.v1.instagram_webhook")

    sample_payload = {
        "object": "instagram",
        "entry": [
            {
                "id": _DUMMY_IG_ACCOUNT_ID,
                "time": 1764400000000,
                "messaging": [
                    {
                        "sender": {"id": "igsid-buyer-1001"},
                        "recipient": {"id": _DUMMY_IG_ACCOUNT_ID},
                        "timestamp": 1764400000123,
                        "message": {
                            "mid": "m_valid_1",
                            "text": "Private message content should not be logged",
                        },
                    }
                ],
            }
        ],
    }
    raw_valid = json.dumps(sample_payload).encode("utf-8")

    # 1. Valid signed POST event
    caplog.clear()
    ok_resp = client.post(
        WEBHOOK_URL,
        content=raw_valid,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_body(raw_valid),
        },
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json() == {
        "status": "ok",
        "received_messages": 1,
        "ignored_echoes": 0,
        "ignored_non_messages": 0,
        "ignored_unknown": 0,
        "duplicates_skipped": 0,
    }
    _assert_no_sensitive_leaks(
        response_text=ok_resp.text,
        caplog=caplog,
        extra_sensitive=(
            "Private message content should not be logged",
            "igsid-buyer-1001",
            "m_valid_1",
        ),
    )
    info_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    for expected_token in (
        "received_messages=1",
        "ignored_echoes=0",
        "ignored_non_messages=0",
        "ignored_unknown=0",
        "duplicates_skipped=0",
        "with_sender_id=1",
        "with_message_id=1",
        "with_text=1",
    ):
        assert expected_token in info_logs

    # 2. Invalid signature -> HTTP 403
    caplog.clear()
    bad_sig_resp = client.post(
        WEBHOOK_URL,
        content=raw_valid,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_body(raw_valid, secret="wrong-app-secret"),
        },
    )
    assert bad_sig_resp.status_code == 403
    _assert_no_sensitive_leaks(
        response_text=bad_sig_resp.text,
        caplog=caplog,
        extra_sensitive=(
            "Private message content should not be logged",
            "igsid-buyer-1001",
        ),
    )

    # 3. Missing signature -> HTTP 403
    caplog.clear()
    missing_sig_resp = client.post(
        WEBHOOK_URL,
        content=raw_valid,
        headers={"Content-Type": "application/json"},
    )
    assert missing_sig_resp.status_code == 403
    _assert_no_sensitive_leaks(
        response_text=missing_sig_resp.text,
        caplog=caplog,
        extra_sensitive=("Private message content should not be logged",),
    )

    # 4. Malformed JSON with valid signature -> HTTP 400 without crashing
    malformed_raw = b"{not-valid-json"
    caplog.clear()
    malformed_resp = client.post(
        WEBHOOK_URL,
        content=malformed_raw,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_body(malformed_raw),
        },
    )
    assert malformed_resp.status_code == 400
    _assert_no_sensitive_leaks(
        response_text=malformed_resp.text,
        caplog=caplog,
        extra_sensitive=("not-valid-json",),
    )

    # 5. Missing configured app secret fails closed (never skips signature check)
    _configure_webhook_env(monkeypatch, enabled=True, app_secret="")
    no_secret_resp = client.post(
        WEBHOOK_URL,
        content=raw_valid,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_body(raw_valid),
        },
    )
    assert no_secret_resp.status_code == 503


def test_post_webhook_echo_non_message_unknown_and_duplicate_handling(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _configure_webhook_env(monkeypatch, enabled=True)
    client = TestClient(app)
    caplog.set_level(logging.INFO, logger="app.api.v1.instagram_webhook")

    # Echo + non-message (read receipt, postback, comment change) + unknown structure
    mixed_payload: dict[str, Any] = {
        "object": "instagram",
        "entry": [
            {
                "id": _DUMMY_IG_ACCOUNT_ID,
                "time": 1764400001000,
                "messaging": [
                    {
                        "sender": {"id": _DUMMY_IG_ACCOUNT_ID},
                        "recipient": {"id": "igsid-buyer-2002"},
                        "timestamp": 1764400001001,
                        "message": {
                            "mid": "m_echo_1",
                            "text": "Seller outbound echo text",
                            "is_echo": True,
                        },
                    },
                    {
                        "sender": {"id": "igsid-buyer-2002"},
                        "recipient": {"id": _DUMMY_IG_ACCOUNT_ID},
                        "timestamp": 1764400001002,
                        "read": {"mid": "m_read_1"},
                    },
                    {
                        "sender": {"id": "igsid-buyer-2002"},
                        "recipient": {"id": _DUMMY_IG_ACCOUNT_ID},
                        "timestamp": 1764400001003,
                        "postback": {"title": "Track order", "payload": "TRACK"},
                    },
                    "unexpected-non-dict-item",
                ],
                "changes": [
                    {
                        "field": "comments",
                        "value": {"id": "comment-1", "text": "Nice product!"},
                    }
                ],
            }
        ],
    }
    raw_mixed = json.dumps(mixed_payload).encode("utf-8")
    caplog.clear()
    mixed_resp = client.post(
        WEBHOOK_URL,
        content=raw_mixed,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_body(raw_mixed),
        },
    )
    assert mixed_resp.status_code == 200
    assert mixed_resp.json() == {
        "status": "ok",
        "received_messages": 0,
        "ignored_echoes": 1,
        "ignored_non_messages": 3,
        "ignored_unknown": 1,
        "duplicates_skipped": 0,
    }
    _assert_no_sensitive_leaks(
        response_text=mixed_resp.text,
        caplog=caplog,
        extra_sensitive=(
            "Seller outbound echo text",
            "Nice product!",
            "igsid-buyer-2002",
        ),
    )

    # Unknown top-level payload structure acknowledges safely without crashing
    unknown_payload = {"unexpected_key": "value", "entry": "not-a-list"}
    raw_unknown = json.dumps(unknown_payload).encode("utf-8")
    unknown_resp = client.post(
        WEBHOOK_URL,
        content=raw_unknown,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_body(raw_unknown),
        },
    )
    assert unknown_resp.status_code == 200
    assert unknown_resp.json() == {
        "status": "ok",
        "received_messages": 0,
        "ignored_echoes": 0,
        "ignored_non_messages": 0,
        "ignored_unknown": 1,
        "duplicates_skipped": 0,
    }

    # Duplicate message IDs are skipped within a batch and on retry
    dup_payload = {
        "object": "instagram",
        "entry": [
            {
                "id": _DUMMY_IG_ACCOUNT_ID,
                "messaging": [
                    {
                        "sender": {"id": "igsid-buyer-3003"},
                        "recipient": {"id": _DUMMY_IG_ACCOUNT_ID},
                        "timestamp": 1764400002001,
                        "message": {"mid": "m_dup_1", "text": "Hi there"},
                    },
                    {
                        "sender": {"id": "igsid-buyer-3003"},
                        "recipient": {"id": _DUMMY_IG_ACCOUNT_ID},
                        "timestamp": 1764400002001,
                        "message": {"mid": "m_dup_1", "text": "Hi there"},
                    },
                ],
            }
        ],
    }
    raw_dup = json.dumps(dup_payload).encode("utf-8")
    first_dup_resp = client.post(
        WEBHOOK_URL,
        content=raw_dup,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_body(raw_dup),
        },
    )
    assert first_dup_resp.status_code == 200
    assert first_dup_resp.json()["received_messages"] == 1
    assert first_dup_resp.json()["duplicates_skipped"] == 1

    retry_dup_resp = client.post(
        WEBHOOK_URL,
        content=raw_dup,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_body(raw_dup),
        },
    )
    assert retry_dup_resp.status_code == 200
    assert retry_dup_resp.json()["received_messages"] == 0
    assert retry_dup_resp.json()["duplicates_skipped"] == 2


def test_parse_instagram_webhook_payload_extracts_fields_without_side_effects() -> None:
    payload = {
        "object": "instagram",
        "entry": [
            {
                "id": _DUMMY_IG_ACCOUNT_ID,
                "messaging": [
                    {
                        "sender": {"id": "igsid-buyer-4004"},
                        "recipient": {"id": _DUMMY_IG_ACCOUNT_ID},
                        "timestamp": 1764400003000,
                        "message": {
                            "mid": "m_msg_1",
                            "text": "Do you have leather totes?",
                        },
                    },
                    {
                        "sender": {"id": _DUMMY_IG_ACCOUNT_ID},
                        "recipient": {"id": "igsid-buyer-4004"},
                        "timestamp": 1764400003005,
                        "message": {
                            "mid": "m_echo_2",
                            "text": "Automated echo",
                            "is_echo": True,
                        },
                    },
                    {
                        "sender": {"id": "igsid-buyer-4004"},
                        "recipient": {"id": _DUMMY_IG_ACCOUNT_ID},
                        "timestamp": 1764400003010,
                        "message": {"mid": "m_del_1", "is_deleted": True},
                    },
                ],
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "sender": {"id": "igsid-buyer-5005"},
                            "recipient": {"id": _DUMMY_IG_ACCOUNT_ID},
                            "timestamp": "1764400003020",
                            "message": {
                                "mid": "m_change_1",
                                "text": "Hello via changes format",
                            },
                        },
                    }
                ],
            }
        ],
    }

    parsed = parse_instagram_webhook_payload(payload)

    assert parsed.object_type == "instagram"
    assert parsed.ignored_echoes == 1
    assert parsed.ignored_non_messages == 1
    assert parsed.ignored_unknown == 0
    assert len(parsed.events) == 2

    first, second = parsed.events
    assert first.entry_id == _DUMMY_IG_ACCOUNT_ID
    assert first.sender_id == "igsid-buyer-4004"
    assert first.recipient_id == _DUMMY_IG_ACCOUNT_ID
    assert first.message_id == "m_msg_1"
    assert first.timestamp == 1764400003000
    assert first.text == "Do you have leather totes?"
    assert first.source_format == "messaging"

    assert second.sender_id == "igsid-buyer-5005"
    assert second.message_id == "m_change_1"
    assert second.timestamp == "1764400003020"
    assert second.text == "Hello via changes format"
    assert second.source_format == "changes"
