"""Async Meta Instagram Messaging client (Unified Login) and webhook HMAC-SHA256 verification."""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import time
from collections.abc import Sequence
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, SecretStr

from app.integrations.instagram_config import (
    InstagramConfigurationError,
    InstagramSettings,
    get_instagram_settings,
)

logger = logging.getLogger(__name__)

DEFAULT_INSTAGRAM_GRAPH_BASE_URL = "https://graph.facebook.com"
MAX_INSTAGRAM_TEXT_LENGTH = 1000
MAX_INSTAGRAM_TEXT_BYTES = 1000

_SHA256_HEX_PATTERN = re.compile(r"^[0-9a-fA-F]{64}$")
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(Bearer\s+)[^\s\"']+", re.IGNORECASE), r"\1[REDACTED]"),
    (
        re.compile(r"([?&](?:access_token|app_secret|verify_token)=)[^&\s\"']+", re.IGNORECASE),
        r"\1[REDACTED]",
    ),
)


class InstagramIntegrationError(Exception):
    """Base error for live Instagram integration failures."""


class InstagramSignatureError(InstagramIntegrationError):
    """Raised when a Meta webhook X-Hub-Signature-256 signature fails verification."""


class InstagramAPIError(InstagramIntegrationError):
    """Raised when the official Instagram Messaging API rejects or fails a request."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        error_code: int | None = None,
        error_subcode: int | None = None,
        error_type: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.error_subcode = error_subcode
        self.error_type = error_type


class InstagramAPITimeoutError(InstagramAPIError):
    """Raised when the Instagram Messaging API request exceeds its timeout."""


class InstagramSendMessageResult(BaseModel):
    """Structured response metadata returned by Instagram Messaging API sends."""

    model_config = ConfigDict(frozen=True)

    recipient_id: str
    message_id: str | None = None


def _sanitize_instagram_text(
    raw: str | None,
    *,
    secrets_to_redact: Sequence[str] = (),
) -> str:
    """Scrub tokens, secrets, and query parameters from any message before logging/raising."""
    if not raw:
        return "No upstream error message supplied."
    cleaned = raw.strip()
    for secret in secrets_to_redact:
        if secret:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    for pattern, replacement in _SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    if len(cleaned) > 300:
        return f"{cleaned[:297]}..."
    return cleaned


def truncate_utf8_text(
    text: str,
    *,
    max_bytes: int = MAX_INSTAGRAM_TEXT_BYTES,
) -> str:
    """Truncate text cleanly at codepoint boundaries so its UTF-8 encoding fits max_bytes."""
    cleaned = text.strip()
    if max_bytes <= 0:
        return ""
    if len(cleaned.encode("utf-8")) <= max_bytes:
        return cleaned

    ellipsis = "..."
    ellipsis_bytes = len(ellipsis.encode("utf-8"))
    budget = max_bytes - ellipsis_bytes if max_bytes > ellipsis_bytes else max_bytes

    parts: list[str] = []
    used = 0
    for ch in cleaned:
        ch_bytes = len(ch.encode("utf-8"))
        if used + ch_bytes > budget:
            break
        parts.append(ch)
        used += ch_bytes

    truncated = "".join(parts).rstrip()
    if not truncated:
        raw_parts: list[str] = []
        raw_used = 0
        for ch in cleaned:
            ch_bytes = len(ch.encode("utf-8"))
            if raw_used + ch_bytes > max_bytes:
                break
            raw_parts.append(ch)
            raw_used += ch_bytes
        return "".join(raw_parts)

    return f"{truncated}{ellipsis}" if max_bytes > ellipsis_bytes else truncated


def _unwrap_secret(secret: str | SecretStr | None) -> str:
    if secret is None:
        return ""
    if isinstance(secret, SecretStr):
        return secret.get_secret_value().strip()
    return secret.strip()


def verify_meta_webhook_signature(
    *,
    raw_body: bytes,
    signature_header: str | None,
    app_secret: str | SecretStr | None,
) -> bool:
    """Verify Meta X-Hub-Signature-256 against raw request bytes using constant-time compare.

    Raises InstagramConfigurationError if app_secret is unset. Returns False for missing,
    malformed, or mismatched signatures.
    """
    secret_value = _unwrap_secret(app_secret)
    if not secret_value:
        raise InstagramConfigurationError(
            "INSTAGRAM_APP_SECRET is not configured for webhook signature verification."
        )

    if not isinstance(raw_body, (bytes, bytearray)):
        return False

    if not isinstance(signature_header, str):
        return False

    cleaned_header = signature_header.strip()
    if not cleaned_header.startswith("sha256="):
        return False

    provided_hex = cleaned_header[len("sha256=") :]
    if not _SHA256_HEX_PATTERN.fullmatch(provided_hex):
        return False

    expected_hex = hmac.new(
        secret_value.encode("utf-8"),
        bytes(raw_body),
        hashlib.sha256,
    ).hexdigest()

    return hmac.compare_digest(expected_hex, provided_hex.lower())


def require_valid_meta_webhook_signature(
    *,
    raw_body: bytes,
    signature_header: str | None,
    app_secret: str | SecretStr | None,
) -> None:
    """Validate Meta webhook signature and raise InstagramSignatureError when invalid."""
    if not verify_meta_webhook_signature(
        raw_body=raw_body,
        signature_header=signature_header,
        app_secret=app_secret,
    ):
        raise InstagramSignatureError("Invalid or missing X-Hub-Signature-256.")


def _extract_meta_error_details(
    response: httpx.Response,
    *,
    secrets_to_redact: Sequence[str],
) -> tuple[int | None, int | None, str | None, str]:
    error_code: int | None = None
    error_subcode: int | None = None
    error_type: str | None = None
    raw_message: str | None = None

    try:
        decoded = response.json()
    except ValueError:
        decoded = None

    if isinstance(decoded, dict):
        err_obj = decoded.get("error")
        if isinstance(err_obj, dict):
            if isinstance(err_obj.get("code"), int):
                error_code = err_obj["code"]
            if isinstance(err_obj.get("error_subcode"), int):
                error_subcode = err_obj["error_subcode"]
            if isinstance(err_obj.get("type"), str) and err_obj["type"].strip():
                error_type = err_obj["type"].strip()
            if isinstance(err_obj.get("message"), str) and err_obj["message"].strip():
                raw_message = err_obj["message"].strip()

    if not raw_message:
        raw_message = response.text.strip() or f"Instagram API returned HTTP {response.status_code}."

    return (
        error_code,
        error_subcode,
        error_type,
        _sanitize_instagram_text(raw_message, secrets_to_redact=secrets_to_redact),
    )


class InstagramMessagingClient:
    """Async HTTP client for Meta's Instagram API with Unified Login (Facebook Login for Business)."""

    def __init__(
        self,
        *,
        settings: InstagramSettings | None = None,
        base_url: str = DEFAULT_INSTAGRAM_GRAPH_BASE_URL,
        client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings or get_instagram_settings()
        self._base_url = base_url.rstrip("/")
        self._external_client = client
        self._transport = transport

    def _require_send_credentials(self) -> tuple[str, str]:
        if "INSTAGRAM_GRAPH_API_VERSION" in self._settings.invalid_fields:
            raise InstagramConfigurationError(
                "INSTAGRAM_GRAPH_API_VERSION must follow 'v<major>.<minor>' format."
            )
        token = (
            self._settings.access_token.get_secret_value().strip()
            if self._settings.access_token
            else ""
        )
        if not token:
            raise InstagramConfigurationError(
                "INSTAGRAM_ACCESS_TOKEN is not configured."
            )
        account_id = (self._settings.business_account_id or "").strip()
        if not account_id:
            raise InstagramConfigurationError(
                "INSTAGRAM_BUSINESS_ACCOUNT_ID is not configured."
            )
        if account_id.lower() == "me":
            raise InstagramConfigurationError(
                "INSTAGRAM_BUSINESS_ACCOUNT_ID must be the explicit Instagram professional account ID, not 'me'."
            )
        return token, account_id

    async def send_text_message(
        self,
        *,
        recipient_igsid: str,
        text: str,
    ) -> InstagramSendMessageResult:
        """Send a DM text reply via POST https://graph.facebook.com/{graph_version}/{ig_account_id}/messages.

        Uses the explicit Instagram professional account ID and Bearer System User Access Token
        (SUAT) per Meta's Unified Login / Facebook Login for Business path (never /me/messages).
        """
        token, account_id = self._require_send_credentials()

        cleaned_recipient = recipient_igsid.strip()
        if not cleaned_recipient:
            raise InstagramIntegrationError("recipient_igsid cannot be blank.")

        cleaned_text = text.strip()
        if not cleaned_text:
            raise InstagramIntegrationError("Instagram reply text cannot be blank.")
        if len(cleaned_text.encode("utf-8")) > MAX_INSTAGRAM_TEXT_BYTES:
            raise InstagramIntegrationError(
                f"Instagram reply text exceeds {MAX_INSTAGRAM_TEXT_BYTES} UTF-8 bytes."
            )

        url = (
            f"{self._base_url}/{self._settings.graph_api_version}"
            f"/{account_id}/messages"
        )
        payload: dict[str, Any] = {
            "recipient": {"id": cleaned_recipient},
            "message": {"text": cleaned_text},
        }
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }
        secrets = (token,)
        started = time.perf_counter()

        try:
            if self._external_client is not None:
                response = await self._external_client.post(
                    url,
                    json=payload,
                    headers=headers,
                    timeout=self._settings.timeout_seconds,
                )
            else:
                async with httpx.AsyncClient(
                    timeout=self._settings.timeout_seconds,
                    transport=self._transport,
                ) as owned_client:
                    response = await owned_client.post(
                        url,
                        json=payload,
                        headers=headers,
                    )
        except httpx.TimeoutException as exc:
            latency_ms = int(round((time.perf_counter() - started) * 1000))
            logger.error(
                "Instagram Messaging API timed out graph_version=%s latency_ms=%d",
                self._settings.graph_api_version,
                latency_ms,
            )
            raise InstagramAPITimeoutError(
                "Instagram Messaging API request timed out."
            ) from exc
        except httpx.RequestError as exc:
            latency_ms = int(round((time.perf_counter() - started) * 1000))
            safe_reason = _sanitize_instagram_text(
                f"{type(exc).__name__}: {exc}",
                secrets_to_redact=secrets,
            )
            logger.error(
                "Instagram Messaging API network failure graph_version=%s latency_ms=%d reason=%s",
                self._settings.graph_api_version,
                latency_ms,
                safe_reason,
            )
            raise InstagramAPIError(
                "Unable to reach the Instagram Messaging API."
            ) from exc

        latency_ms = int(round((time.perf_counter() - started) * 1000))
        if response.status_code < 200 or response.status_code >= 300:
            error_code, error_subcode, error_type, safe_msg = (
                _extract_meta_error_details(
                    response,
                    secrets_to_redact=secrets,
                )
            )
            logger.error(
                "Instagram Messaging API error http_status=%d error_code=%s error_type=%s graph_version=%s latency_ms=%d message=%s",
                response.status_code,
                error_code,
                error_type or "none",
                self._settings.graph_api_version,
                latency_ms,
                safe_msg,
            )
            raise InstagramAPIError(
                f"Instagram Messaging API failed (HTTP {response.status_code}): {safe_msg}",
                status_code=response.status_code,
                error_code=error_code,
                error_subcode=error_subcode,
                error_type=error_type,
            )

        try:
            body = response.json()
        except ValueError as exc:
            raise InstagramAPIError(
                "Instagram Messaging API returned invalid JSON.",
                status_code=response.status_code,
            ) from exc

        if not isinstance(body, dict):
            raise InstagramAPIError(
                "Instagram Messaging API returned an unexpected payload format.",
                status_code=response.status_code,
            )

        returned_recipient = str(body.get("recipient_id") or cleaned_recipient)
        raw_message_id = body.get("message_id")
        message_id = (
            str(raw_message_id).strip()
            if isinstance(raw_message_id, str) and raw_message_id.strip()
            else None
        )

        logger.info(
            "Instagram Messaging API reply sent http_status=%d graph_version=%s latency_ms=%d",
            response.status_code,
            self._settings.graph_api_version,
            latency_ms,
        )
        return InstagramSendMessageResult(
            recipient_id=returned_recipient,
            message_id=message_id,
        )
