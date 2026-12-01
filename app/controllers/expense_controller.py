from datetime import date
from typing import List, Optional
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.expense import Expense
from app.schemas.expense import ExpenseCreate
from app.services.audit_service import AuditService


class ExpenseController:
    @staticmethod
    async def get_multi(
        db: AsyncSession,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        category: Optional[str] = None,
        skip: int = 0,
        limit: int = 100,
    ) -> List[Expense]:
        stmt = select(Expense).order_by(desc(Expense.expense_date), desc(Expense.id))
        if start_date:
            stmt = stmt.where(Expense.expense_date >= start_date)
        if end_date:
            stmt = stmt.where(Expense.expense_date <= end_date)
        if category and category != "all":
            stmt = stmt.where(Expense.category == category)
        return (await db.execute(stmt.offset(skip).limit(limit))).scalars().all()

    @staticmethod
    async def create(db: AsyncSession, payload: ExpenseCreate, user_id: int) -> Expense:
        expense = Expense(
            description=payload.description,
            category=payload.category,
            amount_usd=payload.amount_usd,
            amount_bs=payload.amount_bs,
            exchange_rate=payload.exchange_rate,
            currency=payload.currency,
            payment_method=payload.payment_method,
            expense_date=payload.expense_date,
            notes=payload.notes,
            user_id=user_id,
        )
        db.add(expense)
        await db.commit()
        await db.refresh(expense)

        await AuditService.log_action(
            db,
            user_id=user_id,
            action="CREATE_EXPENSE",
            table_name="expenses",
            details=f"Gasto '{payload.description}' ({payload.category}): ${payload.amount_usd:.2f}",
        )
        return expense

    @staticmethod
    async def delete(db: AsyncSession, expense_id: int, user_id: int) -> bool:
        expense = (
            await db.execute(select(Expense).where(Expense.id == expense_id))
        ).scalars().first()
        if not expense:
            return False

        desc_txt = expense.description
        amt = expense.amount_usd
        await db.delete(expense)
        await db.commit()

        await AuditService.log_action(
            db,
            user_id=user_id,
            action="DELETE_EXPENSE",
            table_name="expenses",
            details=f"Eliminado gasto #{expense_id} ('{desc_txt}', ${amt:.2f})",
        )
        return True
