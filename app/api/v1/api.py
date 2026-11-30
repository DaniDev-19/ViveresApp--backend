from fastapi import APIRouter
from app.api.v1 import routes
from app.api.v1.routes.inventory import router as inventory_router

api_router = APIRouter()
api_router.include_router(routes.auth.router, tags=["auth"])
api_router.include_router(routes.users.router, prefix="/users", tags=["users"])
api_router.include_router(routes.notifications.router, prefix="/notifications", tags=["notifications"])
api_router.include_router(routes.audit_logs.router, prefix="/audit", tags=["audit"])
api_router.include_router(routes.exchange_rates.router, prefix="/rates", tags=["rates"])
api_router.include_router(routes.sales.router, prefix="/sales", tags=["sales"])
api_router.include_router(routes.sale_items.router, prefix="/sale-items", tags=["sale-items"])
api_router.include_router(routes.payments.router, prefix="/payments", tags=["payments"])
api_router.include_router(routes.products.router, prefix="/products", tags=["products"])
api_router.include_router(routes.categories.router, prefix="/categories", tags=["categories"])
api_router.include_router(routes.providers.router, prefix="/providers", tags=["providers"])
api_router.include_router(routes.reports.router, prefix="/reports", tags=["reports"])
api_router.include_router(routes.purchase_orders.router, prefix="/purchases", tags=["purchases"])
api_router.include_router(routes.purchase_items.router, prefix="/purchase-items", tags=["purchase-items"])
api_router.include_router(routes.web_orders.router, prefix="/web-orders", tags=["web-orders"])
api_router.include_router(routes.web_order_items.router, prefix="/web-order-items", tags=["web-order-items"])
api_router.include_router(routes.customers.router, prefix="/customers", tags=["customers"])
api_router.include_router(routes.upload.router, prefix="/uploads", tags=["uploads"])
api_router.include_router(routes.deliveries.router, prefix="/deliveries", tags=["deliveries"])
api_router.include_router(routes.returns.router, prefix="/returns", tags=["returns"])
api_router.include_router(routes.exchanges.router, prefix="/exchanges", tags=["exchanges"])
api_router.include_router(routes.emails.router, prefix="/emails", tags=["emails"])
api_router.include_router(routes.settings.router, prefix="/settings", tags=["settings"])
api_router.include_router(routes.backups.router, prefix="/backups", tags=["backups"])
api_router.include_router(inventory_router, prefix="/inventory", tags=["inventory"])


