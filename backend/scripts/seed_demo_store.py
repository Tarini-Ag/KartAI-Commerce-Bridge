"""Idempotent development-only seed script for KartAI local demo seller and store."""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import select
from sqlalchemy.orm import Session

BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.db.session import ENV_FILE, get_engine  # noqa: E402
from app.models.seller import Seller  # noqa: E402
from app.models.store import Store  # noqa: E402

DEMO_SELLER_NAME = "KartAI Demo Seller"
DEMO_SELLER_EMAIL = "demo-seller@kartai.local"
DEMO_STORE_NAME = "KartAI Demo Store"
DEMO_STORE_SLUG = "kartai-demo-store"
DEMO_STORE_CURRENCY = "INR"
DEMO_STORE_TIMEZONE = "Asia/Kolkata"


@dataclass(frozen=True, slots=True)
class SeedResult:
    seller_id: str
    seller_created: bool
    store_id: str
    store_name: str
    store_slug: str
    store_created: bool


def _assert_development_environment() -> None:
    load_dotenv(dotenv_path=ENV_FILE)
    app_env = (os.getenv("APP_ENV") or os.getenv("ENVIRONMENT") or "development").strip().lower()
    if app_env == "production":
        raise RuntimeError(
            "Refusing to run demo store seed when APP_ENV/ENVIRONMENT is 'production'."
        )


def ensure_demo_seller_and_store(db: Session) -> SeedResult:
    """Create or reuse the single local demo seller and store without duplicating rows."""
    seller = db.scalar(select(Seller).where(Seller.email == DEMO_SELLER_EMAIL))
    seller_created = False
    if seller is None:
        seller = Seller(
            name=DEMO_SELLER_NAME,
            email=DEMO_SELLER_EMAIL,
            status="active",
        )
        db.add(seller)
        db.flush()
        seller_created = True

    store = db.scalar(select(Store).where(Store.slug == DEMO_STORE_SLUG))
    store_created = False
    if store is None:
        store = Store(
            seller_id=seller.id,
            name=DEMO_STORE_NAME,
            slug=DEMO_STORE_SLUG,
            default_currency=DEMO_STORE_CURRENCY,
            timezone=DEMO_STORE_TIMEZONE,
            is_active=True,
        )
        db.add(store)
        db.flush()
        store_created = True
    elif store.seller_id != seller.id:
        raise RuntimeError(
            f"Existing store slug '{DEMO_STORE_SLUG}' belongs to a different seller."
        )

    db.commit()
    return SeedResult(
        seller_id=str(seller.id),
        seller_created=seller_created,
        store_id=str(store.id),
        store_name=store.name,
        store_slug=store.slug,
        store_created=store_created,
    )


def upsert_demo_env_vars(env_path: Path, store_id: str) -> None:
    """Safely upsert non-secret local demo store flags in backend/.env without touching secrets."""
    existing_lines = (
        env_path.read_text(encoding="utf-8").splitlines()
        if env_path.exists()
        else []
    )
    updates = {
        "APP_ENV": "development",
        "ENABLE_DEMO_STORE": "true",
        "DEMO_STORE_ID": store_id,
    }
    seen: set[str] = set()
    next_lines: list[str] = []

    for line in existing_lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            next_lines.append(line)
            continue
        key = line.split("=", 1)[0].strip()
        if key in updates:
            next_lines.append(f"{key}={updates[key]}")
            seen.add(key)
        else:
            next_lines.append(line)

    for key, value in updates.items():
        if key not in seen:
            next_lines.append(f"{key}={value}")

    env_path.write_text("\n".join(next_lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Idempotently seed one local demo seller and demo store."
    )
    parser.add_argument(
        "--configure-env",
        action="store_true",
        help="Write ENABLE_DEMO_STORE=true and DEMO_STORE_ID into backend/.env.",
    )
    args = parser.parse_args()

    _assert_development_environment()
    engine = get_engine()
    with Session(bind=engine, expire_on_commit=False) as db:
        result = ensure_demo_seller_and_store(db)

    if args.configure_env:
        upsert_demo_env_vars(ENV_FILE, result.store_id)

    print(
        f"Demo seller: {result.seller_id} "
        f"({'created' if result.seller_created else 'already existed'})"
    )
    print(
        f"Demo store : {result.store_id} ({result.store_name}, slug={result.store_slug}) "
        f"({'created' if result.store_created else 'already existed'})"
    )
    if args.configure_env:
        print(f"Updated {ENV_FILE.name} with ENABLE_DEMO_STORE=true and DEMO_STORE_ID={result.store_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
