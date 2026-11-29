"""Isolated Meta Instagram webhook verification, event parsing, and deduplication (Phase 2)."""

from __future__ import annotations

import hmac
import threading
import time
from collections import OrderedDict
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, SecretStr

from app.integrations.instagram_client import InstagramIntegrationError, _unwrap_secret
from app.integrations.instagram_config import InstagramConfigurationError


class InstagramWebhookVerificationError(InstagramIntegrationError):
    """Raised when a Meta webhook GET subscription verification challenge fails."""


class InstagramIncomingMessageEvent(BaseModel):
    """Normalized non-echo incoming Instagram message event extracted from a verified webhook."""

    model_config = ConfigDict(frozen=True)

    entry_id: str | None = None
    sender_id: str | None = None
    recipient_id: str | None = None
    message_id: str | None = None
    timestamp: int | str | None = None
    text: str | None = None
    has_attachments: bool = False
    source_format: Literal["messaging", "changes"] = "messaging"


class InstagramWebhookParseResult(BaseModel):
    """Structured parse summary of a verified Meta webhook payload."""

    model_config = ConfigDict(frozen=True)

    object_type: str | None = None
    events: tuple[InstagramIncomingMessageEvent, ...] = ()
    ignored_echoes: int = 0
    ignored_non_messages: int = 0
    ignored_unknown: int = 0
    duplicates_skipped: int = 0


class InstagramWebhookAckResponse(BaseModel):
    """Secret-free, PII-free acknowledgement payload returned to Meta webhook POSTs."""

    model_config = ConfigDict(frozen=True)

    status: str = "ok"
    received_messages: int = 0
    ignored_echoes: int = 0
    ignored_non_messages: int = 0
    ignored_unknown: int = 0
    duplicates_skipped: int = 0


class BoundedWebhookEventDeduplicator:
    """In-memory bounded TTL deduplicator for webhook message IDs (no DB persistence)."""

    def __init__(self, *, max_entries: int = 2048, ttl_seconds: float = 3600.0) -> None:
        self._max_entries = max_entries
        self._ttl_seconds = ttl_seconds
        self._seen: OrderedDict[str, float] = OrderedDict()
        self._lock = threading.Lock()

    def mark_if_new(self, key: str, *, now: float | None = None) -> bool:
        """Return True and record key if not seen within TTL; False if already seen."""
        current = time.monotonic() if now is None else now
        cutoff = current - self._ttl_seconds
        with self._lock:
            expired_keys = [
                existing_key
                for existing_key, seen_at in self._seen.items()
                if seen_at <= cutoff
            ]
            for expired_key in expired_keys:
                self._seen.pop(expired_key, None)

            if key in self._seen:
                self._seen.move_to_end(key)
                return False

            self._seen[key] = current
            while len(self._seen) > self._max_entries:
                self._seen.popitem(last=False)
            return True

    def reset(self) -> None:
        """Clear all recorded keys (primarily for deterministic unit tests)."""
        with self._lock:
            self._seen.clear()


def verify_webhook_challenge(
    *,
    mode: str | None,
    verify_token: str | None,
    challenge: str | None,
    expected_verify_token: SecretStr | str | None,
) -> str:
    """Validate Meta GET webhook challenge parameters using constant-time comparison."""
    expected = _unwrap_secret(expected_verify_token)
    if not expected:
        raise InstagramConfigurationError(
            "INSTAGRAM_WEBHOOK_VERIFY_TOKEN is not configured."
        )

    cleaned_mode = mode.strip() if isinstance(mode, str) else ""
    cleaned_challenge = challenge if isinstance(challenge, str) and challenge != "" else ""
    provided_token = verify_token if isinstance(verify_token, str) else ""

    if cleaned_mode != "subscribe" or not cleaned_challenge or not provided_token:
        raise InstagramWebhookVerificationError("Webhook verification failed.")

    if not hmac.compare_digest(provided_token, expected):
        raise InstagramWebhookVerificationError("Webhook verification failed.")

    return cleaned_challenge


def _clean_identifier(value: Any) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return None


def _clean_timestamp(value: Any) -> int | str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return None


def _classify_messaging_item(
    item: Any,
    *,
    entry_id: str | None,
    source_format: Literal["messaging", "changes"],
) -> tuple[
    Literal["message", "echo", "non_message", "unknown"],
    InstagramIncomingMessageEvent | None,
]:
    if not isinstance(item, dict):
        return "unknown", None

    message_obj = item.get("message")
    if message_obj is None:
        return "non_message", None
    if not isinstance(message_obj, dict):
        return "unknown", None

    if bool(message_obj.get("is_echo")):
        return "echo", None
    if bool(message_obj.get("is_deleted")):
        return "non_message", None

    message_id = _clean_identifier(message_obj.get("mid"))
    raw_text = message_obj.get("text")
    text = raw_text if isinstance(raw_text, str) else None
    attachments = message_obj.get("attachments")
    has_attachments = isinstance(attachments, list) and len(attachments) > 0

    if message_id is None and text is None and not has_attachments:
        return "unknown", None

    sender_raw = item.get("sender")
    recipient_raw = item.get("recipient")
    sender_id = (
        _clean_identifier(sender_raw.get("id")) if isinstance(sender_raw, dict) else None
    )
    recipient_id = (
        _clean_identifier(recipient_raw.get("id"))
        if isinstance(recipient_raw, dict)
        else None
    )
    timestamp = _clean_timestamp(item.get("timestamp"))

    return (
        "message",
        InstagramIncomingMessageEvent(
            entry_id=entry_id,
            sender_id=sender_id,
            recipient_id=recipient_id,
            message_id=message_id,
            timestamp=timestamp,
            text=text,
            has_attachments=has_attachments,
            source_format=source_format,
        ),
    )


def parse_instagram_webhook_payload(
    payload: Any,
    *,
    deduplicator: BoundedWebhookEventDeduplicator | None = None,
) -> InstagramWebhookParseResult:
    """Safely parse an Instagram webhook JSON payload without throwing on unknown shapes."""
    if not isinstance(payload, dict):
        return InstagramWebhookParseResult(ignored_unknown=1)

    raw_object = payload.get("object")
    object_type = raw_object.strip() if isinstance(raw_object, str) and raw_object.strip() else None
    if object_type != "instagram":
        return InstagramWebhookParseResult(object_type=object_type, ignored_unknown=1)

    entries = payload.get("entry")
    if not isinstance(entries, list):
        return InstagramWebhookParseResult(object_type=object_type, ignored_unknown=1)

    extracted: list[InstagramIncomingMessageEvent] = []
    seen_in_batch: set[str] = set()
    ignored_echoes = 0
    ignored_non_messages = 0
    ignored_unknown = 0
    duplicates_skipped = 0

    def _record(
        kind: Literal["message", "echo", "non_message", "unknown"],
        event: InstagramIncomingMessageEvent | None,
    ) -> None:
        nonlocal ignored_echoes, ignored_non_messages, ignored_unknown, duplicates_skipped
        if kind == "echo":
            ignored_echoes += 1
            return
        if kind == "non_message":
            ignored_non_messages += 1
            return
        if kind == "unknown" or event is None:
            ignored_unknown += 1
            return

        if event.message_id:
            dedup_key = f"{event.entry_id or ''}:{event.message_id}"
            if dedup_key in seen_in_batch:
                duplicates_skipped += 1
                return
            if deduplicator is not None and not deduplicator.mark_if_new(dedup_key):
                duplicates_skipped += 1
                return
            seen_in_batch.add(dedup_key)

        extracted.append(event)

    for entry in entries:
        if not isinstance(entry, dict):
            ignored_unknown += 1
            continue

        entry_id = _clean_identifier(entry.get("id"))
        has_known_container = False

        if "messaging" in entry:
            messaging_items = entry.get("messaging")
            if isinstance(messaging_items, list):
                has_known_container = True
                for item in messaging_items:
                    kind, event = _classify_messaging_item(
                        item,
                        entry_id=entry_id,
                        source_format="messaging",
                    )
                    _record(kind, event)
            else:
                ignored_unknown += 1

        if "changes" in entry:
            changes_items = entry.get("changes")
            if isinstance(changes_items, list):
                has_known_container = True
                for change in changes_items:
                    if not isinstance(change, dict):
                        ignored_unknown += 1
                        continue
                    field_name = change.get("field")
                    if field_name == "messages":
                        kind, event = _classify_messaging_item(
                            change.get("value"),
                            entry_id=entry_id,
                            source_format="changes",
                        )
                        _record(kind, event)
                    elif isinstance(field_name, str) and field_name.strip():
                        ignored_non_messages += 1
                    else:
                        ignored_unknown += 1
            else:
                ignored_unknown += 1

        if not has_known_container and "messaging" not in entry and "changes" not in entry:
            ignored_unknown += 1

    return InstagramWebhookParseResult(
        object_type=object_type,
        events=tuple(extracted),
        ignored_echoes=ignored_echoes,
        ignored_non_messages=ignored_non_messages,
        ignored_unknown=ignored_unknown,
        duplicates_skipped=duplicates_skipped,
    )
