"""Environment configuration and non-secret readiness status for live Instagram integration."""

from __future__ import annotations

import os
import re
import uuid
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, SecretStr

BACKEND_ROOT = Path(__file__).resolve().parent.parent.parent
ENV_FILE = BACKEND_ROOT / ".env"

DEFAULT_INSTAGRAM_GRAPH_API_VERSION = "v27.0"
DEFAULT_INSTAGRAM_API_TIMEOUT_SECONDS = 10.0

_GRAPH_VERSION_PATTERN = re.compile(r"^v\d+\.\d+$")


class InstagramConfigurationError(Exception):
    """Raised when required live Instagram configuration is missing or invalid."""


def _is_truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def _clean_secret(env_var: str) -> SecretStr | None:
    raw = (os.getenv(env_var) or "").strip()
    return SecretStr(raw) if raw else None


def _clean_str(env_var: str) -> str | None:
    raw = (os.getenv(env_var) or "").strip()
    return raw or None


class InstagramSettings(BaseModel):
    """Validated Meta Instagram API (Unified Login) configuration with masked secret storage."""

    model_config = ConfigDict(frozen=True)

    webhook_enabled: bool = False
    auto_reply_enabled: bool = False
    graph_api_version: str = Field(default=DEFAULT_INSTAGRAM_GRAPH_API_VERSION)
    timeout_seconds: float = Field(
        default=DEFAULT_INSTAGRAM_API_TIMEOUT_SECONDS, gt=0.0, le=60.0
    )
    app_secret: SecretStr | None = None
    webhook_verify_token: SecretStr | None = None
    access_token: SecretStr | None = None
    business_account_id: str | None = None
    store_id: uuid.UUID | None = None
    invalid_fields: tuple[str, ...] = ()

    @property
    def has_app_secret(self) -> bool:
        return bool(self.app_secret and self.app_secret.get_secret_value())

    @property
    def has_webhook_verify_token(self) -> bool:
        return bool(
            self.webhook_verify_token and self.webhook_verify_token.get_secret_value()
        )

    @property
    def has_access_token(self) -> bool:
        return bool(self.access_token and self.access_token.get_secret_value())

    @property
    def has_business_account_id(self) -> bool:
        return bool(self.business_account_id)

    @property
    def has_store_id(self) -> bool:
        return self.store_id is not None


class InstagramIntegrationReadiness(BaseModel):
    """Secret-free readiness status for live Instagram Messaging & Webhooks (Unified Login)."""

    model_config = ConfigDict(frozen=True)

    enabled: bool
    auto_reply_enabled: bool
    configured: bool
    webhook_signature_ready: bool
    webhook_verify_ready: bool
    messaging_ready: bool
    store_configured: bool
    auto_reply_ready: bool
    graph_api_version: str
    business_account_id: str | None
    store_id: uuid.UUID | None
    missing_fields: list[str] = Field(default_factory=list)
    invalid_fields: list[str] = Field(default_factory=list)


def get_instagram_settings() -> InstagramSettings:
    """Load Instagram settings from env/.env safely without breaking startup on missing values."""
    load_dotenv(dotenv_path=ENV_FILE, override=False)

    invalid_fields: list[str] = []

    raw_version = (os.getenv("INSTAGRAM_GRAPH_API_VERSION") or "").strip()
    if not raw_version:
        graph_version = DEFAULT_INSTAGRAM_GRAPH_API_VERSION
    elif _GRAPH_VERSION_PATTERN.fullmatch(raw_version):
        graph_version = raw_version
    else:
        graph_version = DEFAULT_INSTAGRAM_GRAPH_API_VERSION
        invalid_fields.append("INSTAGRAM_GRAPH_API_VERSION")

    raw_timeout = (os.getenv("INSTAGRAM_API_TIMEOUT_SECONDS") or "").strip()
    timeout_seconds = DEFAULT_INSTAGRAM_API_TIMEOUT_SECONDS
    if raw_timeout:
        try:
            parsed_timeout = float(raw_timeout)
            if 0.0 < parsed_timeout <= 60.0:
                timeout_seconds = parsed_timeout
            else:
                invalid_fields.append("INSTAGRAM_API_TIMEOUT_SECONDS")
        except ValueError:
            invalid_fields.append("INSTAGRAM_API_TIMEOUT_SECONDS")

    raw_store_id = (os.getenv("INSTAGRAM_STORE_ID") or "").strip()
    store_id: uuid.UUID | None = None
    if raw_store_id:
        try:
            store_id = uuid.UUID(raw_store_id)
        except ValueError:
            invalid_fields.append("INSTAGRAM_STORE_ID")

    return InstagramSettings(
        webhook_enabled=_is_truthy(os.getenv("INSTAGRAM_WEBHOOK_ENABLED")),
        auto_reply_enabled=_is_truthy(os.getenv("INSTAGRAM_AUTO_REPLY_ENABLED")),
        graph_api_version=graph_version,
        timeout_seconds=timeout_seconds,
        app_secret=_clean_secret("INSTAGRAM_APP_SECRET"),
        webhook_verify_token=_clean_secret("INSTAGRAM_WEBHOOK_VERIFY_TOKEN"),
        access_token=_clean_secret("INSTAGRAM_ACCESS_TOKEN"),
        business_account_id=_clean_str("INSTAGRAM_BUSINESS_ACCOUNT_ID"),
        store_id=store_id,
        invalid_fields=tuple(invalid_fields),
    )


def get_instagram_readiness(
    settings: InstagramSettings | None = None,
) -> InstagramIntegrationReadiness:
    """Return a secret-free readiness snapshot for diagnostics and startup checks."""
    resolved = settings or get_instagram_settings()

    missing: list[str] = []
    if not resolved.has_app_secret:
        missing.append("INSTAGRAM_APP_SECRET")
    if not resolved.has_webhook_verify_token:
        missing.append("INSTAGRAM_WEBHOOK_VERIFY_TOKEN")
    if not resolved.has_access_token:
        missing.append("INSTAGRAM_ACCESS_TOKEN")
    if not resolved.has_business_account_id:
        missing.append("INSTAGRAM_BUSINESS_ACCOUNT_ID")
    if not resolved.has_store_id and "INSTAGRAM_STORE_ID" not in resolved.invalid_fields:
        missing.append("INSTAGRAM_STORE_ID")

    webhook_signature_ready = resolved.has_app_secret
    webhook_verify_ready = resolved.has_webhook_verify_token
    messaging_ready = (
        resolved.has_access_token
        and resolved.has_business_account_id
        and "INSTAGRAM_GRAPH_API_VERSION" not in resolved.invalid_fields
    )
    store_configured = (
        resolved.has_store_id and "INSTAGRAM_STORE_ID" not in resolved.invalid_fields
    )

    configured = (
        not missing
        and not resolved.invalid_fields
        and webhook_signature_ready
        and webhook_verify_ready
        and messaging_ready
        and store_configured
    )

    auto_reply_ready = (
        resolved.webhook_enabled
        and resolved.auto_reply_enabled
        and webhook_signature_ready
        and messaging_ready
        and store_configured
    )

    return InstagramIntegrationReadiness(
        enabled=resolved.webhook_enabled,
        auto_reply_enabled=resolved.auto_reply_enabled,
        configured=configured,
        webhook_signature_ready=webhook_signature_ready,
        webhook_verify_ready=webhook_verify_ready,
        messaging_ready=messaging_ready,
        store_configured=store_configured,
        auto_reply_ready=auto_reply_ready,
        graph_api_version=resolved.graph_api_version,
        business_account_id=resolved.business_account_id,
        store_id=resolved.store_id,
        missing_fields=missing,
        invalid_fields=list(resolved.invalid_fields),
    )
