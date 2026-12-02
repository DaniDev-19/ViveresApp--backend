from datetime import datetime, timezone
from typing import Dict, List
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.cash_session import CashMovement, CashSession
from app.models.credit import CreditPayment
from app.models.payment import Payment
from app.models.sale import Sale, SaleStatus
from app.schemas.cash_session import (
    CashMovementCreate,
    CashSessionClose,
    CashSessionOpen,
    CashSessionSummary,
)
from app.services.audit_service import AuditService


class CashSessionController:
    @staticmethod
    async def get_open_session(db: AsyncSession, user_id: int) -> CashSession | None:
        stmt = (
            select(CashSession)
            .where(CashSession.user_id == user_id, CashSession.status == "open")
            .options(selectinload(CashSession.movements), selectinload(CashSession.user))
            .order_by(desc(CashSession.opened_at))
        )
        return (await db.execute(stmt)).scalars().first()

    @staticmethod
    async def open_session(
        db: AsyncSession, user_id: int, payload: CashSessionOpen
    ) -> CashSessionSummary:
        existing = await CashSessionController.get_open_session(db, user_id)
        if existing:
            raise ValueError("Ya tienes una caja abierta en este turno. Ciérrala antes de abrir otra.")

        session = CashSession(
            user_id=user_id,
            status="open",
            opening_usd=payload.opening_usd,
            opening_bs=payload.opening_bs,
            notes=payload.notes,
        )
        db.add(session)
        await db.commit()
        await db.refresh(session)

        await AuditService.log_action(
            db,
            user_id=user_id,
            action="OPEN_CASH_SESSION",
            table_name="cash_sessions",
            details=f"Apertura de caja #{session.id}: ${payload.opening_usd:.2f} / Bs. {payload.opening_bs:.2f}",
        )
        return await CashSessionController.build_summary(db, session.id)

    @staticmethod
    async def add_movement(
        db: AsyncSession, session_id: int, user_id: int, payload: CashMovementCreate
    ) -> CashSessionSummary:
        session = (
            await db.execute(select(CashSession).where(CashSession.id == session_id))
        ).scalars().first()
        if not session or session.status != "open":
            raise ValueError("No se encontró una sesión de caja abierta.")

        mov = CashMovement(
            session_id=session.id,
            user_id=user_id,
            movement_type=payload.movement_type,
            currency=payload.currency,
            amount=payload.amount,
            reason=payload.reason,
        )
        db.add(mov)
        await db.commit()

        await AuditService.log_action(
            db,
            user_id=user_id,
            action="CASH_MOVEMENT",
            table_name="cash_movements",
            details=f"Movimiento ({payload.movement_type}) en caja #{session.id}: {payload.amount:.2f} {payload.currency} - {payload.reason}",
        )
        return await CashSessionController.build_summary(db, session.id)

    @staticmethod
    async def build_summary(db: AsyncSession, session_id: int) -> CashSessionSummary:
        stmt = (
            select(CashSession)
            .where(CashSession.id == session_id)
            .options(selectinload(CashSession.movements), selectinload(CashSession.user))
        )
        session = (await db.execute(stmt)).scalars().first()
        if not session:
            raise ValueError("Sesión de caja no encontrada")

        end_time = session.closed_at or datetime.now(timezone.utc)

        # Ventas completadas del usuario durante el turno
        q_sales = (
            select(Sale)
            .where(
                Sale.user_id == session.user_id,
                Sale.status != SaleStatus.CANCELLED,
                Sale.created_at >= session.opened_at,
                Sale.created_at <= end_time,
            )
            .options(selectinload(Sale.payments))
        )
        sales = (await db.execute(q_sales)).scalars().all()

        sales_cash_usd = 0.0
        sales_cash_bs = 0.0
        digital_totals: Dict[str, float] = {}

        for s in sales:
            for p in s.payments:
                m = (p.method or "Otro").strip()
                if m == "Efectivo_USD":
                    sales_cash_usd += float(p.amount or 0.0)
                elif m == "Efectivo_BS":
                    sales_cash_bs += float(p.amount or 0.0)
                else:
                    label = m.replace("_", " ")
                    digital_totals[label] = digital_totals.get(label, 0.0) + float(p.amount_usd_equivalent or 0.0)

        # Incluir abonos de fiado (CreditPayment) cobrados por el cajero durante el turno
        q_cp = select(CreditPayment).where(
            CreditPayment.user_id == session.user_id,
            CreditPayment.created_at >= session.opened_at,
            CreditPayment.created_at <= end_time,
        )
        for cp in (await db.execute(q_cp)).scalars().all():
            pm = (cp.payment_method or "Otro").strip()
            pm_low = pm.lower()
            if "efectivo" in pm_low and (cp.currency or "USD").upper() == "USD":
                sales_cash_usd += float(cp.amount_usd or 0.0)
            elif "efectivo" in pm_low and (cp.currency or "USD").upper() == "VES":
                sales_cash_bs += float(cp.amount_bs or 0.0)
            else:
                label = f"{pm} (Abono Fiado)"
                digital_totals[label] = digital_totals.get(label, 0.0) + float(cp.amount_usd or 0.0)

        mov_in_usd = sum(m.amount for m in session.movements if m.movement_type == "in" and m.currency == "USD")
        mov_out_usd = sum(m.amount for m in session.movements if m.movement_type == "out" and m.currency == "USD")
        mov_in_bs = sum(m.amount for m in session.movements if m.movement_type == "in" and m.currency == "VES")
        mov_out_bs = sum(m.amount for m in session.movements if m.movement_type == "out" and m.currency == "VES")

        expected_usd = float(session.opening_usd or 0.0) + sales_cash_usd + mov_in_usd - mov_out_usd
        expected_bs = float(session.opening_bs or 0.0) + sales_cash_bs + mov_in_bs - mov_out_bs

        return CashSessionSummary(
            session_id=session.id,
            status=session.status,
            opened_at=session.opened_at,
            closed_at=session.closed_at,
            username=session.user.username if session.user else f"User #{session.user_id}",
            opening_usd=float(session.opening_usd or 0.0),
            opening_bs=float(session.opening_bs or 0.0),
            sales_cash_usd=round(sales_cash_usd, 2),
            sales_cash_bs=round(sales_cash_bs, 2),
            movements_in_usd=round(mov_in_usd, 2),
            movements_out_usd=round(mov_out_usd, 2),
            movements_in_bs=round(mov_in_bs, 2),
            movements_out_bs=round(mov_out_bs, 2),
            expected_usd=round(expected_usd, 2),
            expected_bs=round(expected_bs, 2),
            counted_usd=session.counted_usd,
            counted_bs=session.counted_bs,
            difference_usd=float(session.difference_usd or 0.0),
            difference_bs=float(session.difference_bs or 0.0),
            digital_totals={k: round(v, 2) for k, v in digital_totals.items()},
            sales_count=len(sales),
            notes=session.notes,
            movements=sorted(session.movements, key=lambda x: x.created_at, reverse=True),
        )

    @staticmethod
    async def close_session(
        db: AsyncSession, session_id: int, user_id: int, payload: CashSessionClose
    ) -> CashSessionSummary:
        session = (
            await db.execute(select(CashSession).where(CashSession.id == session_id))
        ).scalars().first()
        if not session or session.status != "open":
            raise ValueError("La sesión de caja no está abierta o no existe.")

        summary = await CashSessionController.build_summary(db, session.id)
        diff_usd = round(payload.counted_usd - summary.expected_usd, 2)
        diff_bs = round(payload.counted_bs - summary.expected_bs, 2)

        session.closed_at = datetime.now(timezone.utc)
        session.status = "closed"
        session.expected_usd = summary.expected_usd
        session.expected_bs = summary.expected_bs
        session.counted_usd = payload.counted_usd
        session.counted_bs = payload.counted_bs
        session.difference_usd = diff_usd
        session.difference_bs = diff_bs
        if payload.notes:
            session.notes = payload.notes

        await db.commit()

        await AuditService.log_action(
            db,
            user_id=user_id,
            action="CLOSE_CASH_SESSION",
            table_name="cash_sessions",
            details=f"Cierre caja #{session.id}: Esperado (${summary.expected_usd:.2f} / Bs.{summary.expected_bs:.2f}), Contado (${payload.counted_usd:.2f} / Bs.{payload.counted_bs:.2f}), Dif (${diff_usd:.2f} / Bs.{diff_bs:.2f})",
        )
        return await CashSessionController.build_summary(db, session.id)

    @staticmethod
    async def list_history(db: AsyncSession, limit: int = 30) -> List[CashSessionSummary]:
        stmt = select(CashSession).order_by(desc(CashSession.opened_at)).limit(limit)
        sessions = (await db.execute(stmt)).scalars().all()
        results = []
        for s in sessions:
            results.append(await CashSessionController.build_summary(db, s.id))
        return results
