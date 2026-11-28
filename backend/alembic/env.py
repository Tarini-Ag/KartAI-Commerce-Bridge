"""Alembic migration environment configured for KartAI Commerce Bridge."""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

# Register all ORM models onto Base.metadata before autogenerate inspection.
import app.models  # noqa: F401
from app.db import Base, get_database_url

# Alembic Config object providing access to alembic.ini settings.
config = context.config

# Configure Python logging from alembic.ini when present.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _resolve_database_url() -> str:
    """Resolve normalized DATABASE_URL from environment/.env without logging secrets."""
    url = get_database_url()
    if not url:
        raise RuntimeError(
            "DATABASE_URL is not configured. Set it in backend/.env or environment variables."
        )
    return url


def run_migrations_offline() -> None:
    """Run migrations in offline SQL generation mode."""
    url = _resolve_database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in online mode using SSL-enforced Psycopg 3 engine."""
    url = _resolve_database_url()
    connectable = create_engine(
        url,
        poolclass=pool.NullPool,
        connect_args={"sslmode": "require"},
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
