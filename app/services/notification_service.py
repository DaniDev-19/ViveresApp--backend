from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.notification import Notification


class NotificationService:
    @staticmethod
    async def create_notification(
        db: AsyncSession, title: str, message: str, type: str = "info"
    ) -> Notification:
        notification = Notification(title=title, message=message, type=type)
        db.add(notification)
        await db.flush()
        return notification

    @staticmethod
    async def _has_unread_with_titles(db: AsyncSession, titles: tuple[str, ...]) -> bool:
        res = await db.execute(
            select(func.count(Notification.id)).where(
                Notification.is_read == False,
                Notification.title.in_(titles),
            )
        )
        return (res.scalar() or 0) > 0

    @staticmethod
    async def sync_system_alerts(db: AsyncSession) -> int:
        from app.models.product import Product
        from app.models.web_order import WebOrder

        created = 0

        zero_res = await db.execute(select(func.count(Product.id)).where(Product.stock_quantity == 0))
        zero_count = zero_res.scalar() or 0
        if zero_count > 0 and not await NotificationService._has_unread_with_titles(db, ("Productos Agotados",)):
            await NotificationService.create_notification(
                db,
                title="Productos Agotados",
                message=f"Hay {zero_count} producto(s) sin existencia (0 unidades) en el inventario.",
                type="danger",
            )
            created += 1

        low_res = await db.execute(
            select(func.count(Product.id)).where(
                Product.stock_quantity > 0,
                Product.stock_quantity <= Product.min_stock_level,
            )
        )
        low_count = low_res.scalar() or 0
        if low_count > 0 and not await NotificationService._has_unread_with_titles(db, ("Alerta de Stock Bajo",)):
            await NotificationService.create_notification(
                db,
                title="Alerta de Stock Bajo",
                message=f"Hay {low_count} producto(s) por debajo o igual al stock mínimo.",
                type="warning",
            )
            created += 1

        pending_res = await db.execute(
            select(func.count(WebOrder.id)).where(WebOrder.status == "PENDING")
        )
        pending_count = pending_res.scalar() or 0
        if pending_count > 0 and not await NotificationService._has_unread_with_titles(
            db, ("Pedidos Web Pendientes", "Nuevo Pedido Web")
        ):
            await NotificationService.create_notification(
                db,
                title="Pedidos Web Pendientes",
                message=f"Tienes {pending_count} pedido(s) web pendiente(s) por revisar.",
                type="info",
            )
            created += 1

        if created > 0:
            await db.commit()
        return created
