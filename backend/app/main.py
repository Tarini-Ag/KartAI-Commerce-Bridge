import os
from datetime import datetime, timezone
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.v1 import api_v1_router
from app.db import get_db

APP_NAME = "KartAI Commerce Bridge API"
APP_VERSION = "0.1.0"

raw_origins = os.getenv("CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000")
cors_origins = [origin.strip() for origin in raw_origins.split(",") if origin.strip()]
cors_origin_regex = (os.getenv("CORS_ORIGIN_REGEX") or "").strip() or None

app = FastAPI(
    title=APP_NAME,
    version=APP_VERSION,
    description="Step 1 foundation API for KartAI Commerce Bridge.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_origin_regex=cors_origin_regex,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

app.include_router(api_v1_router)


@app.get("/")
def read_root() -> dict[str, str]:
    """Return basic service metadata."""
    return {
        "service": "kartai-commerce-bridge-backend",
        "version": APP_VERSION,
        "health": "/health",
        "db_health": "/health/db",
        "docs": "/docs",
    }


@app.get("/health")
def health_check() -> dict[str, str]:
    """Return service health status for readiness and dashboard checks."""
    return {
        "status": "ok",
        "service": "kartai-commerce-bridge-backend",
        "version": APP_VERSION,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/health/db")
def database_health_check(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Verify PostgreSQL connectivity by executing SELECT 1."""
    try:
        result = db.execute(text("SELECT 1")).scalar_one()
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database connectivity check failed.",
        ) from exc

    if result != 1:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Unexpected database connectivity response.",
        )

    return {
        "status": "ok",
        "database": "connected",
        "check": result,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
