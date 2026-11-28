"""Development-only endpoint exposing the configured local demo store scope."""

from __future__ import annotations

import os
import uuid

from dotenv import load_dotenv
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.db.session import ENV_FILE
from app.models.store import Store

router = APIRouter(prefix="/demo-store", tags=["demo"])


class DemoStoreResponse(BaseModel):
    """Public metadata for the single explicitly configured local demo store."""

    store_id: uuid.UUID
    name: str
    slug: str
    default_currency: str
    timezone: str


def _is_truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def resolve_configured_demo_store(db: Session) -> Store:
    """Resolve the active local demo Store when explicitly enabled in non-production."""
    load_dotenv(dotenv_path=ENV_FILE, override=False)

    app_env = (os.getenv("APP_ENV") or os.getenv("ENVIRONMENT") or "development").strip().lower()
    if app_env == "production":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Demo store discovery is disabled in production.",
        )

    if not _is_truthy(os.getenv("ENABLE_DEMO_STORE")):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Local demo store is not enabled.",
        )

    raw_store_id = (os.getenv("DEMO_STORE_ID") or "").strip()
    if not raw_store_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="DEMO_STORE_ID is not configured.",
        )

    try:
        demo_store_uuid = uuid.UUID(raw_store_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Configured DEMO_STORE_ID is not a valid UUID.",
        ) from exc

    store = db.scalar(
        select(Store).where(
            Store.id == demo_store_uuid,
            Store.is_active.is_(True),
        )
    )
    if store is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Configured demo store was not found or is inactive.",
        )
    return store


@router.get("", response_model=DemoStoreResponse)
def get_configured_demo_store(db: Session = Depends(get_db)) -> DemoStoreResponse:
    """Return the single server-configured local demo store when explicitly enabled.

    Disabled in production or whenever ENABLE_DEMO_STORE / DEMO_STORE_ID are unset.
    Does not accept user-supplied store identifiers or expose any other store.
    """
    store = resolve_configured_demo_store(db)
    return DemoStoreResponse(
        store_id=store.id,
        name=store.name,
        slug=store.slug,
        default_currency=store.default_currency,
        timezone=store.timezone,
    )
