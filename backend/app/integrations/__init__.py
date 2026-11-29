"""Official Meta Instagram API (Unified Login) integration foundation and webhook receiver."""

from app.integrations.instagram_client import (
    MAX_INSTAGRAM_TEXT_BYTES,
    InstagramAPIError,
    InstagramAPITimeoutError,
    InstagramIntegrationError,
    InstagramMessagingClient,
    InstagramSendMessageResult,
    InstagramSignatureError,
    require_valid_meta_webhook_signature,
    truncate_utf8_text,
    verify_meta_webhook_signature,
)
from app.integrations.instagram_config import (
    DEFAULT_INSTAGRAM_API_TIMEOUT_SECONDS,
    DEFAULT_INSTAGRAM_GRAPH_API_VERSION,
    InstagramConfigurationError,
    InstagramIntegrationReadiness,
    InstagramSettings,
    get_instagram_readiness,
    get_instagram_settings,
)
from app.integrations.instagram_service import (
    InstagramEventProcessingOutcome,
    process_instagram_webhook_events,
    process_single_instagram_event,
)
from app.integrations.instagram_webhook import (
    BoundedWebhookEventDeduplicator,
    InstagramIncomingMessageEvent,
    InstagramWebhookAckResponse,
    InstagramWebhookParseResult,
    InstagramWebhookVerificationError,
    parse_instagram_webhook_payload,
    verify_webhook_challenge,
)

__all__ = [
    "BoundedWebhookEventDeduplicator",
    "DEFAULT_INSTAGRAM_API_TIMEOUT_SECONDS",
    "DEFAULT_INSTAGRAM_GRAPH_API_VERSION",
    "InstagramAPIError",
    "InstagramAPITimeoutError",
    "InstagramConfigurationError",
    "InstagramEventProcessingOutcome",
    "InstagramIncomingMessageEvent",
    "InstagramIntegrationError",
    "InstagramIntegrationReadiness",
    "InstagramMessagingClient",
    "InstagramSendMessageResult",
    "InstagramSettings",
    "InstagramSignatureError",
    "InstagramWebhookAckResponse",
    "InstagramWebhookParseResult",
    "InstagramWebhookVerificationError",
    "MAX_INSTAGRAM_TEXT_BYTES",
    "get_instagram_readiness",
    "get_instagram_settings",
    "parse_instagram_webhook_payload",
    "process_instagram_webhook_events",
    "process_single_instagram_event",
    "require_valid_meta_webhook_signature",
    "truncate_utf8_text",
    "verify_meta_webhook_signature",
    "verify_webhook_challenge",
]
