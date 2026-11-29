"""API v1 router aggregation."""

from fastapi import APIRouter

from app.api.v1.assistant import router as assistant_router
from app.api.v1.customers import router as customers_router
from app.api.v1.demo import router as demo_router
from app.api.v1.instagram_simulator import router as instagram_simulator_router
from app.api.v1.instagram_webhook import router as instagram_webhook_router
from app.api.v1.inventory import router as inventory_router
from app.api.v1.orders import router as orders_router
from app.api.v1.products import router as products_router
from app.api.v1.storefront import router as storefront_router
from app.api.v1.whatsapp_simulator import router as whatsapp_simulator_router

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(products_router)
api_v1_router.include_router(inventory_router)
api_v1_router.include_router(customers_router)
api_v1_router.include_router(orders_router)
api_v1_router.include_router(demo_router)
api_v1_router.include_router(storefront_router)
api_v1_router.include_router(assistant_router)
api_v1_router.include_router(whatsapp_simulator_router)
api_v1_router.include_router(instagram_simulator_router)
api_v1_router.include_router(instagram_webhook_router)
