"""Database engine and session management using SQLAlchemy 2.x and Psycopg 3."""

from __future__ import annotations

import os
from collections.abc import Generator
from pathlib import Path

from dotenv import load_dotenv
from fastapi import HTTPException, status
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

BACKEND_ROOT = Path(__file__).resolve().parent.parent.parent
ENV_FILE = BACKEND_ROOT / ".env"

# Load local backend/.env without overriding already-set process environment variables.
load_dotenv(dotenv_path=ENV_FILE)


def normalize_database_url(raw_url: str) -> str:
    """Normalize PostgreSQL URLs to use the SQLAlchemy Psycopg 3 dialect."""
    cleaned = raw_url.strip()
    if cleaned.startswith("postgres://"):
        return f"postgresql+psycopg://{cleaned.removeprefix('postgres://')}"
    if cleaned.startswith("postgresql://"):
        return f"postgresql+psycopg://{cleaned.removeprefix('postgresql://')}"
    return cleaned


def get_database_url() -> str | None:
    """Read DATABASE_URL from environment/.env and return normalized SQLAlchemy URL."""
    load_dotenv(dotenv_path=ENV_FILE)
    raw_url = os.getenv("DATABASE_URL")
    if not raw_url or not raw_url.strip():
        return None
    return normalize_database_url(raw_url)


def _build_engine() -> Engine | None:
    normalized_url = get_database_url()
    if not normalized_url:
        return None
    return create_engine(
        normalized_url,
        pool_pre_ping=True,
        connect_args={"sslmode": "require"},
    )


engine: Engine | None = _build_engine()
SessionLocal = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
)


def get_engine() -> Engine:
    """Return the configured SQLAlchemy engine, initializing from env if needed."""
    global engine
    if engine is None:
        engine = _build_engine()
        if engine is not None:
            SessionLocal.configure(bind=engine)
    if engine is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database connection is not configured.",
        )
    return engine


def get_db() -> Generator[Session, None, None]:
    """Yield a managed SQLAlchemy session and close it after request completion."""
    active_engine = get_engine()
    db = Session(
        bind=active_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    try:
        yield db
    finally:
        db.close()
