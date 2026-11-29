"""Idempotent development-only seed script for the KartAI Demo Store product catalogue."""

from __future__ import annotations

import argparse
import os
import sys
import uuid
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import select
from sqlalchemy.orm import Session

BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.api.v1.demo import resolve_configured_demo_store  # noqa: E402
from app.api.v1.inventory import create_inventory, update_inventory  # noqa: E402
from app.api.v1.products import create_product, update_product  # noqa: E402
from app.db.session import ENV_FILE, get_engine  # noqa: E402
from app.models.inventory import Inventory  # noqa: E402
from app.models.product import Product  # noqa: E402
from app.schemas.inventory import InventoryCreate, InventoryUpdate  # noqa: E402
from app.schemas.product import ProductCreate, ProductUpdate  # noqa: E402


@dataclass(frozen=True, slots=True)
class CatalogueSeedItem:
    sku: str
    name: str
    category: str
    price: Decimal
    description: str
    available_quantity: int
    low_stock_threshold: int = 5
    legacy_skus: tuple[str, ...] = ()


DEMO_CATALOGUE: tuple[CatalogueSeedItem, ...] = (
    # Fixes the existing ₹0.00 legacy demo product ('huh') in place without breaking FKs.
    CatalogueSeedItem(
        sku="KRT-CLTH-001",
        legacy_skus=("huh",),
        name="Handloom Cotton Straight Kurta",
        category="Clothing · Kurtas",
        price=Decimal("799.00"),
        description=(
            "Breathable handwoven cotton straight kurta with clean mandarin collar "
            "and side slits for daily and festive wear."
        ),
        available_quantity=10,
        low_stock_threshold=5,
    ),
    # Jewellery (all 5 match "All jewellery products"; 3 silver earrings <= ₹500)
    CatalogueSeedItem(
        sku="KRT-JWL-001",
        name="Oxidized Silver Jhumka Earrings",
        category="Jewellery",
        price=Decimal("399.00"),
        description=(
            "Classic oxidized silver dome jhumka earrings with ghungroo drops, "
            "crafted in lightweight alloy for all-day festive comfort."
        ),
        available_quantity=18,
        low_stock_threshold=5,
    ),
    CatalogueSeedItem(
        sku="KRT-JWL-002",
        name="Minimalist Silver Stud Earrings",
        category="Jewellery",
        price=Decimal("299.00"),
        description=(
            "Everyday antique-finish silver floral stud earrings with push-back "
            "clasps suited for workwear and casual ethnic outfits."
        ),
        available_quantity=24,
        low_stock_threshold=5,
    ),
    CatalogueSeedItem(
        sku="KRT-JWL-003",
        name="Handmade Silver Drop Earrings",
        category="Jewellery",
        price=Decimal("479.00"),
        description=(
            "Artisan hammered silver teardrop earrings finished with fine filigree "
            "detailing and tarnish-resistant polish."
        ),
        available_quantity=3,
        low_stock_threshold=5,
    ),
    CatalogueSeedItem(
        sku="KRT-JWL-004",
        name="Kundan Silver Chandbali Earrings",
        category="Jewellery",
        price=Decimal("1199.00"),
        description=(
            "Statement silver-plated crescent chandbali earrings accented with "
            "mirror kundan stones and faux pearl clusters."
        ),
        available_quantity=8,
        low_stock_threshold=4,
    ),
    CatalogueSeedItem(
        sku="KRT-JWL-005",
        name="Jaipur Meenakari Pearl Necklace",
        category="Jewellery",
        price=Decimal("899.00"),
        description=(
            "Hand-enameled Jaipur meenakari choker necklace finished with ivory "
            "pearl strands and adjustable dori tie."
        ),
        available_quantity=12,
        low_stock_threshold=5,
    ),
    # Clothing (Kurtas under ₹1000 + 1 higher-tier kurta for price filtering)
    CatalogueSeedItem(
        sku="KRT-CLTH-002",
        name="Block-Print Indigo Cotton Kurta",
        category="Clothing · Kurtas",
        price=Decimal("849.00"),
        description=(
            "Jaipuri dabu block-printed indigo cotton kurta stitched in a relaxed "
            "A-line silhouette with three-quarter sleeves."
        ),
        available_quantity=15,
        low_stock_threshold=5,
    ),
    CatalogueSeedItem(
        sku="KRT-CLTH-003",
        name="Lucknowi Chikankari Pastel Kurta",
        category="Clothing · Kurtas",
        price=Decimal("949.00"),
        description=(
            "Soft pastel mulmul cotton kurta featuring hand-inspired shadow-work "
            "chikankari motifs along the yoke and hem."
        ),
        available_quantity=4,
        low_stock_threshold=5,
    ),
    CatalogueSeedItem(
        sku="KRT-CLTH-004",
        name="Festive Zari Silk-Blend Kurta",
        category="Clothing · Kurtas",
        price=Decimal("1399.00"),
        description=(
            "Chanderi silk-blend occasion kurta woven with subtle golden zari "
            "border stripes and full cotton lining."
        ),
        available_quantity=11,
        low_stock_threshold=5,
    ),
    # Accessories
    CatalogueSeedItem(
        sku="KRT-ACC-001",
        name="Banarasi Silk Brocade Potli Bag",
        category="Accessories",
        price=Decimal("649.00"),
        description=(
            "Drawstring Banarasi brocade potli clutch with braided gold-tone "
            "pearl handle for weddings and festive gifting."
        ),
        available_quantity=14,
        low_stock_threshold=5,
    ),
    CatalogueSeedItem(
        sku="KRT-ACC-002",
        name="Handcrafted Kolhapuri Leather Jutti",
        category="Accessories",
        price=Decimal("1249.00"),
        description=(
            "Cushioned artisanal ethnic jutti with fine resham thread embroidery "
            "and durable anti-slip sole."
        ),
        available_quantity=9,
        low_stock_threshold=4,
    ),
    CatalogueSeedItem(
        sku="KRT-ACC-003",
        name="Ajrakh Handblock Modal Stole",
        category="Accessories",
        price=Decimal("549.00"),
        description=(
            "Lightweight Kutch ajrakh-printed modal silk stole with natural dye "
            "palette and hand-knotted tassels."
        ),
        available_quantity=2,
        low_stock_threshold=5,
    ),
    # Home Decor
    CatalogueSeedItem(
        sku="KRT-HOM-001",
        name="Moradabad Hammered Brass Diya Set",
        category="Home Decor",
        price=Decimal("599.00"),
        description=(
            "Pair of traditional Moradabad solid brass oil diyas with hand-hammered "
            "texture for pooja rooms and festive table styling."
        ),
        available_quantity=20,
        low_stock_threshold=5,
    ),
    CatalogueSeedItem(
        sku="KRT-HOM-002",
        name="Khurja Hand-Painted Ceramic Planter",
        category="Home Decor",
        price=Decimal("699.00"),
        description=(
            "Glazed stoneware indoor tabletop planter hand-painted by Khurja "
            "artisans with drainage hole and matching saucer."
        ),
        available_quantity=12,
        low_stock_threshold=4,
    ),
    CatalogueSeedItem(
        sku="KRT-HOM-003",
        name="Kalamkari Cotton Cushion Cover Set",
        category="Home Decor",
        price=Decimal("499.00"),
        description=(
            "Set of 2 16x16 inch pure cotton cushion covers in traditional "
            "kalamkari floral block print with concealed zip closure."
        ),
        available_quantity=16,
        low_stock_threshold=5,
    ),
)


@dataclass(frozen=True, slots=True)
class SeededItemOutcome:
    sku: str
    name: str
    category: str
    price: Decimal
    available_quantity: int
    low_stock_threshold: int
    product_action: str
    inventory_action: str


def _assert_development_environment() -> None:
    load_dotenv(dotenv_path=ENV_FILE)
    app_env = (os.getenv("APP_ENV") or os.getenv("ENVIRONMENT") or "development").strip().lower()
    if app_env == "production":
        raise RuntimeError(
            "Refusing to seed demo catalogue when APP_ENV/ENVIRONMENT is 'production'."
        )


def _find_existing_product(
    db: Session,
    *,
    store_id: uuid.UUID,
    item: CatalogueSeedItem,
) -> Product | None:
    product = db.scalar(
        select(Product).where(
            Product.store_id == store_id,
            Product.sku == item.sku,
        )
    )
    if product is not None:
        return product

    for legacy_sku in item.legacy_skus:
        legacy = db.scalar(
            select(Product).where(
                Product.store_id == store_id,
                Product.sku == legacy_sku,
            )
        )
        if legacy is not None:
            return legacy
    return None


def seed_demo_catalogue(
    db: Session,
    *,
    reset_stock: bool = False,
) -> tuple[uuid.UUID, str, list[SeededItemOutcome]]:
    """Idempotently seed and fix products and inventory for the configured demo store only."""
    store = resolve_configured_demo_store(db)
    outcomes: list[SeededItemOutcome] = []

    for item in DEMO_CATALOGUE:
        existing = _find_existing_product(db, store_id=store.id, item=item)

        if existing is None:
            product = create_product(
                payload=ProductCreate(
                    store_id=store.id,
                    name=item.name,
                    description=item.description,
                    sku=item.sku,
                    category=item.category,
                    price=item.price,
                    currency=store.default_currency,
                    is_active=True,
                ),
                store_id=store.id,
                db=db,
            )
            product_action = "created"
        else:
            patch_fields: dict[str, object] = {}
            if existing.sku != item.sku:
                patch_fields["sku"] = item.sku
            if existing.name != item.name:
                patch_fields["name"] = item.name
            if existing.description != item.description:
                patch_fields["description"] = item.description
            if existing.category != item.category:
                patch_fields["category"] = item.category
            if existing.price != item.price:
                patch_fields["price"] = item.price
            if existing.currency != store.default_currency:
                patch_fields["currency"] = store.default_currency
            if not existing.is_active:
                patch_fields["is_active"] = True

            if patch_fields:
                product = update_product(
                    product_id=existing.id,
                    payload=ProductUpdate(**patch_fields),  # type: ignore[arg-type]
                    store_id=store.id,
                    db=db,
                )
                product_action = "updated"
            else:
                product = existing
                product_action = "unchanged"

        inventory = db.scalar(
            select(Inventory).where(
                Inventory.store_id == store.id,
                Inventory.product_id == product.id,
            )
        )
        if inventory is None:
            inventory = create_inventory(
                payload=InventoryCreate(
                    store_id=store.id,
                    product_id=product.id,
                    available_quantity=item.available_quantity,
                    low_stock_threshold=item.low_stock_threshold,
                ),
                store_id=store.id,
                db=db,
            )
            inventory_action = "created"
        else:
            inv_patch: dict[str, int] = {}
            if reset_stock and inventory.available_quantity != item.available_quantity:
                inv_patch["available_quantity"] = item.available_quantity
            if inventory.low_stock_threshold != item.low_stock_threshold:
                inv_patch["low_stock_threshold"] = item.low_stock_threshold

            if inv_patch:
                inventory = update_inventory(
                    inventory_id=inventory.id,
                    payload=InventoryUpdate(**inv_patch),
                    store_id=store.id,
                    db=db,
                )
                inventory_action = "updated"
            else:
                inventory_action = "unchanged"

        outcomes.append(
            SeededItemOutcome(
                sku=product.sku,
                name=product.name,
                category=product.category or "",
                price=product.price,
                available_quantity=inventory.available_quantity,
                low_stock_threshold=inventory.low_stock_threshold,
                product_action=product_action,
                inventory_action=inventory_action,
            )
        )

    return store.id, store.name, outcomes


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Idempotently seed a realistic Indian e-commerce catalogue for the configured KartAI demo store."
    )
    parser.add_argument(
        "--reset-stock",
        action="store_true",
        help="Reset existing inventory quantities back to the seed defaults.",
    )
    args = parser.parse_args()

    _assert_development_environment()
    engine = get_engine()
    with Session(bind=engine, expire_on_commit=False) as db:
        store_id, store_name, outcomes = seed_demo_catalogue(
            db,
            reset_stock=args.reset_stock,
        )

    print(f"Seeded demo store: {store_name} ({store_id})")
    for row in outcomes:
        low_tag = (
            " [LOW STOCK]"
            if row.available_quantity <= row.low_stock_threshold
            else ""
        )
        print(
            f"  {row.sku:<13} | {row.category:<18} | INR {row.price:>7} | "
            f"qty={row.available_quantity:<2} (thresh={row.low_stock_threshold}){low_tag:<12} | "
            f"product={row.product_action}, inv={row.inventory_action} | {row.name}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
