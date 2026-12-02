from typing import Optional
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.credit import CreditAccount, CreditPayment
from app.models.customer import Customer
from app.schemas.credit import CreditAccountResponse, CreditListResponse, CreditPaymentCreate
from app.services.audit_service import AuditService


class CreditController:
    @staticmethod
    def _to_response(acc: CreditAccount) -> CreditAccountResponse:
        return CreditAccountResponse(
            id=acc.id,
            sale_id=acc.sale_id,
            customer_id=acc.customer_id,
            customer_name=acc.customer.name if acc.customer else "Cliente",
            customer_phone=acc.customer.phone if acc.customer else None,
            customer_cedula=acc.customer.cedula if acc.customer else None,
            total_amount_usd=round(float(acc.total_amount_usd or 0.0), 2),
            paid_amount_usd=round(float(acc.paid_amount_usd or 0.0), 2),
            balance_usd=round(float(acc.balance_usd or 0.0), 2),
            status=acc.status,
            due_date=acc.due_date,
            notes=acc.notes,
            created_at=acc.created_at,
            payments=sorted(acc.payments, key=lambda p: p.created_at, reverse=True),
        )

    @staticmethod
    async def get_multi(
        db: AsyncSession,
        status_filter: Optional[str] = None,
        search: Optional[str] = None,
        skip: int = 0,
        limit: int = 100,
    ) -> CreditListResponse:
        stmt = (
            select(CreditAccount)
            .options(selectinload(CreditAccount.customer), selectinload(CreditAccount.payments))
            .order_by(desc(CreditAccount.created_at))
        )
        if status_filter and status_filter != "all":
            stmt = stmt.where(CreditAccount.status == status_filter)
        if search:
            term = f"%{search.strip()}%"
            stmt = stmt.join(Customer).where(
                (Customer.name.ilike(term)) | (Customer.cedula.ilike(term))
            )

        rows = (await db.execute(stmt.offset(skip).limit(limit))).scalars().all()
        items = [CreditController._to_response(r) for r in rows]
        total_pending = sum(i.balance_usd for i in items if i.status != "paid")
        return CreditListResponse(
            items=items,
            total_count=len(items),
            total_pending_usd=round(total_pending, 2),
        )

    @staticmethod
    async def register_payment(
        db: AsyncSession, credit_id: int, payload: CreditPaymentCreate, user_id: int
    ) -> CreditAccountResponse:
        stmt = (
            select(CreditAccount)
            .where(CreditAccount.id == credit_id)
            .options(selectinload(CreditAccount.customer), selectinload(CreditAccount.payments))
            .with_for_update()
        )
        acc = (await db.execute(stmt)).scalars().first()
        if not acc:
            raise ValueError("Cuenta por cobrar no encontrada")
        if acc.status == "paid" or acc.balance_usd <= 0.01:
            raise ValueError("Esta cuenta ya está completamente pagada")

        if payload.currency == "VES":
            amount_bs = float(payload.amount)
            amount_usd = round(amount_bs / float(payload.exchange_rate), 2)
        else:
            amount_usd = float(payload.amount)
            amount_bs = round(amount_usd * float(payload.exchange_rate), 2)

        if amount_usd <= 0:
            raise ValueError("El monto del abono debe ser mayor a cero")

        # Evitar sobrepago mayor al saldo
        applied_usd = min(amount_usd, float(acc.balance_usd))

        payment = CreditPayment(
            credit_id=acc.id,
            amount_usd=applied_usd,
            amount_bs=amount_bs,
            exchange_rate=payload.exchange_rate,
            currency=payload.currency,
            payment_method=payload.payment_method,
            notes=payload.notes,
            user_id=user_id,
        )
        db.add(payment)

        acc.paid_amount_usd = round(float(acc.paid_amount_usd or 0.0) + applied_usd, 2)
        acc.balance_usd = max(0.0, round(float(acc.total_amount_usd) - acc.paid_amount_usd, 2))
        acc.status = "paid" if acc.balance_usd <= 0.01 else "partial"
        if acc.status == "paid":
            from app.models.sale import Sale, SaleStatus
            sale_obj = (await db.execute(select(Sale).where(Sale.id == acc.sale_id))).scalars().first()
            if sale_obj and sale_obj.status == SaleStatus.CREDIT:
                sale_obj.status = SaleStatus.COMPLETED
                db.add(sale_obj)
        if acc.status == "paid":
            acc.balance_usd = 0.0

        await db.commit()
        await db.refresh(acc, ["customer", "payments"])

        await AuditService.log_action(
            db,
            user_id=user_id,
            action="CREDIT_PAYMENT",
            table_name="credit_payments",
            details=f"Abono de ${applied_usd:.2f} a cuenta #{acc.id} (Venta #{acc.sale_id}). Saldo restante: ${acc.balance_usd:.2f}",
        )
        return CreditController._to_response(acc)
