import os
from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

APP_NAME = "KartAI Commerce Bridge API"
APP_VERSION = "0.1.0"

raw_origins = os.getenv("CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000")
cors_origins = [origin.strip() for origin in raw_origins.split(",") if origin.strip()]

app = FastAPI(
    title=APP_NAME,
    version=APP_VERSION,
    description="Step 1 foundation API for KartAI Commerce Bridge.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "OPTIONS"],
    allow_headers=["*"],
)


@app.get("/")
def read_root() -> dict[str, str]:
    """Return basic service metadata."""
    return {
        "service": "kartai-commerce-bridge-backend",
        "version": APP_VERSION,
        "health": "/health",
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
