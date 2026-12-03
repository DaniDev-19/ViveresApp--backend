from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc, cast, String, func, or_
from datetime import datetime, timedelta
from typing import Optional
from app.models.customer import Customer
from app.models.sale import Sale, SaleStatus
from app.models.sale_item import SaleItem
from app.models.payment import Payment
from app.models.product import Product
from app.schemas.sale import SaleCreate

class SaleController:
    @staticmethod
    def _apply_filters(
        stmt,
        search: str = None,
        only_today: bool = False,
        date_filter: Optional[str] = None,
        payment_method: Optional[str] = None,
        status: Optional[str] = None,
    ):
        if search:
            term = search.strip()
            stmt = stmt.outerjoin(Sale.customer).where(
                or_(
                    cast(Sale.id, String).like(f"%{term}%"),
                    Customer.name.ilike(f"%{term}%"),
                    Customer.cedula.ilike(f"%{term}%"),
                )
            )
        if date_filter:
            try:
                start_date = datetime.strptime(date_filter, "%Y-%m-%d").replace(hour=0, minute=0, second=0, microsecond=0)
                end_date = start_date + timedelta(days=1) - timedelta(microseconds=1)
                stmt = stmt.where(Sale.created_at.between(start_date, end_date))
            except ValueError:
                pass
        elif only_today:
            start_day = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
            stmt = stmt.where(Sale.created_at >= start_day)
        if payment_method:
            stmt = stmt.join(Sale.payments).where(Payment.method == payment_method).distinct()
        if status:
            if status == "returned":
                stmt = stmt.where(Sale.status.in_(["returned", "partially_returned"]))
            else:
                stmt = stmt.where(Sale.status == status)
        return stmt

    @staticmethod
    async def count_multi(
        db: AsyncSession,
        search: str = None,
        only_today: bool = False,
        date_filter: Optional[str] = None,
        payment_method: Optional[str] = None,
        status: Optional[str] = None,
    ) -> int:
        stmt = select(func.count(func.distinct(Sale.id)))
        stmt = SaleController._apply_filters(
            stmt,
            search=search,
            only_today=only_today,
            date_filter=date_filter,
            payment_method=payment_method,
            status=status,
        )
        return int((await db.execute(stmt)).scalar() or 0)

    @staticmethod
    async def get_multi(
        db: AsyncSession, 
        skip: int = 0, 
        limit: int = 100, 
        search: str = None, 
        only_today: bool = False,
        date_filter: Optional[str] = None, 
        payment_method: Optional[str] = None,
        status: Optional[str] = None
    ):
        from sqlalchemy.orm import selectinload

        stmt = select(Sale).options(
            selectinload(Sale.items).selectinload(SaleItem.product),
            selectinload(Sale.payments),
            selectinload(Sale.customer)
        ).order_by(desc(Sale.created_at))

        stmt = SaleController._apply_filters(
            stmt,
            search=search,
            only_today=only_today,
            date_filter=date_filter,
            payment_method=payment_method,
            status=status,
        )
        
        result = await db.execute(stmt.offset(skip).limit(limit))

        sales = result.scalars().all()
        
        # Fetch returns and exchanges to calculate Net total
        from app.models.sale_return import SaleReturn
        from app.models.sale_exchange import SaleExchange
        
        sale_ids = [sale.id for sale in sales]
        if sale_ids:
            returns = (await db.execute(select(SaleReturn).where(SaleReturn.sale_id.in_(sale_ids)))).scalars().all()
            exchanges = (await db.execute(select(SaleExchange).where(SaleExchange.sale_id.in_(sale_ids)))).scalars().all()
            
            returns_by_sale = {}
            for r in returns:
                returns_by_sale[r.sale_id] = returns_by_sale.get(r.sale_id, 0.0) + (r.total_refund_usd or 0.0)
                
            exchanges_by_sale = {}
            for e in exchanges:
                exchanges_by_sale[e.sale_id] = exchanges_by_sale.get(e.sale_id, 0.0) + (e.total_difference_usd or 0.0)

        # Inyección de datos extras en caliente para el Frontend
        for sale in sales:
            sale.net_amount_usd = sale.total_amount_usd or 0.0
            if sale_ids:
                ref = returns_by_sale.get(sale.id, 0.0)
                exc = exchanges_by_sale.get(sale.id, 0.0)
                sale.net_amount_usd = (sale.total_amount_usd or 0.0) - ref + exc

            if sale.customer:
                sale.customer_name = sale.customer.name
                sale.customer_phone = sale.customer.phone
                sale.customer_cedula = sale.customer.cedula
                sale.customer_email = sale.customer.email
            for item in sale.items:
                if item.product:
                    item.name = item.product.name
                    item.barcode = item.product.barcode if item.product else None
        return sales

    @staticmethod
    async def create(db: AsyncSession, sale_in: SaleCreate, user_id: int):
        # Validar que se haya seleccionado un cliente
        if not sale_in.customer_id:
            raise ValueError("Debe seleccionar un cliente para crear la venta")
        
        #  VALIDACIÓN: Detectar si es una venta pagada con dólares (Efectivo_USD, Zelle, Paypal, Zinli)
        # O si es Binance y no se seleccionó cobrar IVA
        is_efectivo_usd = any(
            p.method in ["Efectivo_USD", "Zelle", "Paypal", "Zinli"] or 
            (p.method == "Binance" and not sale_in.charge_binance_tax) 
            for p in sale_in.payments
        )
        
        subtotal_usd = 0.0
        total_tax_usd = 0.0
        db_items = []

        product_ids = [item.product_id for item in sale_in.items]
        stmt = select(Product).where(Product.id.in_(product_ids)).with_for_update()
        result = await db.execute(stmt)
        locked_products = {product.id: product for product in result.scalars().all()}

        for item in sale_in.items:
            product = locked_products.get(item.product_id)
            if not product or product.stock_quantity < item.quantity:
                raise ValueError(f"Stock insuficiente o producto {item.product_id} no encontrado")

            product.stock_quantity -= item.quantity
            if product.stock_quantity == 0:
                from app.services.notification_service import NotificationService
                await NotificationService.create_notification(
                    db,
                    title="Producto Agotado",
                    message=f"{product.name} se quedó sin existencia (0 unidades).",
                    type="danger",
                )
            elif product.stock_quantity <= (product.min_stock_level or 0):
                from app.services.notification_service import NotificationService
                await NotificationService.create_notification(
                    db,
                    title="Stock Bajo",
                    message=f"{product.name} quedó con stock bajo ({product.stock_quantity} u.).",
                    type="warning",
                )

            # Validar precio en servidor contra precio de catálogo o precio oferta oficial
            base_price = float(product.price_usd or 0.0)
            offer_price = float(product.offer_price_usd) if product.offer_price_usd and product.offer_price_usd > 0 else None
            if item.matched_price is not None:
                req_price = float(item.matched_price)
                is_valid_base = abs(req_price - base_price) <= 0.01
                is_valid_offer = offer_price is not None and abs(req_price - offer_price) <= 0.01
                if not (is_valid_base or is_valid_offer):
                    raise ValueError(f"Precio inválido para el producto '{product.name}'")
                price = req_price
            else:
                price = base_price

            item_subtotal = price * item.quantity
            
            # CONDICIONAL DEL IVA: Si paga en efectivo USD, el impuesto se anula (0.0)
            item_tax = 0.0 if is_efectivo_usd else (item_subtotal * product.tax_rate)
            
            subtotal_usd += item_subtotal
            total_tax_usd += item_tax
            
            db_items.append(SaleItem(
                product_id=product.id, quantity=item.quantity, 
                unit_price_usd=price, 
                tax_rate=0.0 if is_efectivo_usd else product.tax_rate, 
                applied_margin=product.profit_margin
            ))

        total_usd = subtotal_usd + total_tax_usd + (sale_in.delivery_amount_usd if sale_in.has_delivery else 0)
        db_sale = Sale(
            total_amount_usd=total_usd, total_tax_usd=total_tax_usd,
            has_delivery=sale_in.has_delivery, delivery_amount_usd=sale_in.delivery_amount_usd,
            user_id=user_id, customer_id=sale_in.customer_id, status="completed"
        )
        db.add(db_sale)
        await db.flush()

        from app.controllers.inventory_controller import InventoryController
        for item in db_items:
            item.sale_id = db_sale.id
            db.add(item)
            await InventoryController.register_movement(
                db=db,
                product_id=item.product_id,
                movement_type="sale",
                quantity_change=-item.quantity,
                reference_id=db_sale.id,
                reference_type="sale",
                notes=f"Venta POS #{db_sale.id}",
                user_id=user_id,
                commit=False
            )

        total_paid_usd = 0.0
        for p_in in sale_in.payments:
            eq_usd = p_in.amount / p_in.exchange_rate if p_in.currency == "VES" else p_in.amount
            total_paid_usd += eq_usd
            payment = Payment(
                sale_id=db_sale.id, method=p_in.method, amount=p_in.amount,
                currency=p_in.currency, exchange_rate=p_in.exchange_rate,
                amount_usd_equivalent=eq_usd,
                reference=(p_in.reference.strip() if p_in.reference else None)
            )
            db.add(payment)

        if sale_in.is_credit:
            from app.models.credit import CreditAccount
            remaining_usd = max(0.0, round(total_usd - total_paid_usd, 2))
            if remaining_usd > 0.01:
                db_sale.status = SaleStatus.CREDIT
                db.add(db_sale)
                credit_status = "partial" if total_paid_usd > 0 else "pending"
                credit_acc = CreditAccount(
                    sale_id=db_sale.id,
                    customer_id=sale_in.customer_id,
                    total_amount_usd=round(total_usd, 2),
                    paid_amount_usd=round(total_paid_usd, 2),
                    balance_usd=remaining_usd,
                    status=credit_status,
                    due_date=sale_in.credit_due_date,
                    notes=sale_in.credit_notes,
                )
                db.add(credit_acc)

        await db.commit()
        await db.refresh(db_sale, ["items", "payments", "customer"])

        from app.services.audit_service import AuditService
        await AuditService.log_action(
            db,
            user_id,
            "CREATE",
            "sales",
            f"Creada venta #{db_sale.id} por ${total_usd:.2f}",
        )

        return db_sale

    @staticmethod
    async def get_by_id(db: AsyncSession, sale_id: int):
        from sqlalchemy.orm import selectinload
        
        stmt = select(Sale).where(Sale.id == sale_id).options(
            selectinload(Sale.items).selectinload(SaleItem.product),
            selectinload(Sale.payments),
            selectinload(Sale.customer)
        )
        result = await db.execute(stmt)
        sale = result.scalar_one_or_none()
        
        if sale:
            if sale.customer:
                sale.customer_name = sale.customer.name
                sale.customer_phone = sale.customer.phone
                sale.customer_cedula = sale.customer.cedula
                sale.customer_email = sale.customer.email
            for item in sale.items:
                if item.product:
                    item.name = item.product.name
                    item.barcode = item.product.barcode if item.product else None
        return sale

    @staticmethod
    async def get_stats(db: AsyncSession):
        now = datetime.now()
        
        # Start of periods
        start_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
        start_week = start_day - timedelta(days=now.weekday())
        start_month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        start_year = now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)

        from app.models.sale_return import SaleReturn
        from app.models.sale_exchange import SaleExchange

        async def get_total(start_date):
            stmt = select(func.sum(Sale.total_amount_usd)).where(
                Sale.created_at >= start_date,
                Sale.status.in_(["completed", "partially_returned", "exchanged", "returned"])
            )
            res = await db.execute(stmt)
            total_sales = res.scalar() or 0.0

            ref_stmt = select(func.sum(SaleReturn.total_refund_usd)).where(
                SaleReturn.created_at >= start_date
            )
            total_refunds = (await db.execute(ref_stmt)).scalar() or 0.0

            ex_stmt = select(func.sum(SaleExchange.total_difference_usd)).where(
                SaleExchange.created_at >= start_date
            )
            total_exchange = (await db.execute(ex_stmt)).scalar() or 0.0

            return total_sales - total_refunds + total_exchange

        return {
            "today": await get_total(start_day),
            "week": await get_total(start_week),
            "month": await get_total(start_month),
            "year": await get_total(start_year)
        }

    @staticmethod
    async def delete(db: AsyncSession, sale_id: int, user_id: int):
        sale = await SaleController.get_by_id(db, sale_id)
        if not sale:
            return None

        # Restaurar stock
        from app.controllers.inventory_controller import InventoryController
        for item in sale.items:
            if item.product:
                item.product.stock_quantity += item.quantity
                await InventoryController.register_movement(
                    db=db,
                    product_id=item.product_id,
                    movement_type="adjustment",
                    quantity_change=item.quantity,
                    reference_id=sale.id,
                    reference_type="sale",
                    notes=f"Venta eliminada #{sale.id}",
                    user_id=user_id,
                    commit=False
                )

        from app.services.audit_service import AuditService
        await AuditService.log_action(db, user_id, "DELETE", "sales", f"Eliminada venta #{sale.id} (${sale.total_amount_usd:.2f})", commit=False)
        await db.delete(sale)
        await db.commit()
        return sale