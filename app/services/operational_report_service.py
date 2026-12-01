import io
from datetime import date, datetime, time
from typing import Optional

from reportlab.lib.pagesizes import letter
from reportlab.lib.units import inch
from reportlab.platypus import SimpleDocTemplate
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.controllers.cash_session_controller import CashSessionController
from app.controllers.setting_controller import SettingController
from app.models.cash_session import CashSession
from app.models.credit import CreditAccount
from app.models.expense import Expense
from app.services.financial_report_service import (
    FinancialReportService,
    _fmt_bs,
    _fmt_usd,
    _period_label,
)


class OperationalReportService:
    """Genera reportes PDF y Excel de Cuentas por Cobrar (Fiados), Gastos Operativos y Arqueos de Caja."""

    @staticmethod
    async def generate_credits_report(
        db: AsyncSession, fmt: str = "pdf", status_filter: Optional[str] = None
    ) -> bytes:
        cfg = await SettingController.get_resolved_config(db)
        rate = await FinancialReportService._get_bcv_rate(db)

        q = (
            select(CreditAccount)
            .options(selectinload(CreditAccount.customer))
            .order_by(desc(CreditAccount.created_at))
        )
        if status_filter and status_filter in ("pending", "partial", "paid"):
            q = q.where(CreditAccount.status == status_filter)
        credits = (await db.execute(q)).scalars().all()

        status_labels = {"pending": "Pendiente", "partial": "Abono Parcial", "paid": "Pagado"}
        total_orig = sum(float(c.total_amount_usd or 0.0) for c in credits)
        total_paid = sum(float(c.paid_amount_usd or 0.0) for c in credits)
        total_bal = sum(float(c.balance_usd or 0.0) for c in credits)

        filter_label = status_labels.get(status_filter or "", "Todas")

        if fmt == "excel":
            rows = []
            for c in credits:
                cname = c.customer.name if c.customer else f"Cliente #{c.customer_id}"
                cphone = (c.customer.phone or "-") if c.customer else "-"
                rows.append([
                    f"#{c.sale_id}",
                    cname,
                    cphone,
                    c.created_at.strftime("%d/%m/%Y") if c.created_at else "-",
                    round(float(c.total_amount_usd or 0.0), 2),
                    round(float(c.paid_amount_usd or 0.0), 2),
                    round(float(c.balance_usd or 0.0), 2),
                    round(float(c.balance_usd or 0.0) * rate, 2),
                    status_labels.get(c.status, c.status),
                ])
            rows.append([
                "TOTALES", "", f"{len(credits)} cuenta(s)", "",
                round(total_orig, 2), round(total_paid, 2), round(total_bal, 2), round(total_bal * rate, 2), "",
            ])
            return FinancialReportService._build_excel_workbook(
                cfg.business_info.name,
                "REPORTE DE CUENTAS POR COBRAR (FIADOS)",
                f"Estado: {filter_label} | Tasa BCV: Bs. {rate:,.2f}",
                ["Venta", "Cliente", "Teléfono", "Fecha", "Total ($)", "Abonado ($)", "Saldo ($)", "Saldo (Bs.)", "Estado"],
                rows,
                highlight_rows=[len(rows)],
            )

        buf = io.BytesIO()
        doc = SimpleDocTemplate(buf, pagesize=letter, topMargin=0.55 * inch, bottomMargin=0.55 * inch)
        elements = []
        FinancialReportService._build_pdf_header(
            elements,
            cfg.business_info.name,
            cfg.business_info.rif,
            "REPORTE DE CUENTAS POR COBRAR (FIADOS)",
            f"Filtro: {filter_label}  •  Cuentas: {len(credits)}  •  Tasa BCV ref: Bs. {rate:,.2f}",
        )

        rows = [["Venta", "Cliente", "Fecha", "Total ($)", "Abonado ($)", "Saldo ($)", "Saldo (Bs.)", "Estado"]]
        for c in credits:
            cname = c.customer.name if c.customer else f"Cliente #{c.customer_id}"
            rows.append([
                f"#{c.sale_id}",
                cname[:28],
                c.created_at.strftime("%d/%m/%Y") if c.created_at else "-",
                _fmt_usd(float(c.total_amount_usd or 0.0)),
                _fmt_usd(float(c.paid_amount_usd or 0.0)),
                _fmt_usd(float(c.balance_usd or 0.0)),
                _fmt_bs(float(c.balance_usd or 0.0), rate),
                status_labels.get(c.status, c.status),
            ])
        total_idx = len(rows)
        rows.append([
            "TOTAL", f"{len(credits)} cta(s)", "",
            _fmt_usd(total_orig), _fmt_usd(total_paid), _fmt_usd(total_bal), _fmt_bs(total_bal, rate), "",
        ])

        elements.append(
            FinancialReportService._styled_table(
                rows,
                [0.55 * inch, 1.65 * inch, 0.78 * inch, 0.78 * inch, 0.82 * inch, 0.78 * inch, 1.05 * inch, 0.79 * inch],
                highlight_rows=[total_idx],
            )
        )
        doc.build(elements)
        return buf.getvalue()

    @staticmethod
    async def generate_expenses_report(
        db: AsyncSession,
        fmt: str = "pdf",
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        category: Optional[str] = None,
    ) -> bytes:
        cfg = await SettingController.get_resolved_config(db)
        rate = await FinancialReportService._get_bcv_rate(db)

        q = select(Expense).order_by(desc(Expense.expense_date), desc(Expense.id))
        if start_date:
            q = q.where(Expense.expense_date >= start_date)
        if end_date:
            q = q.where(Expense.expense_date <= end_date)
        if category:
            q = q.where(Expense.category == category)
        expenses = (await db.execute(q)).scalars().all()

        total_usd = sum(float(e.amount_usd or 0.0) for e in expenses)
        total_bs = sum(float(e.amount_bs or 0.0) for e in expenses)
        period = _period_label(start_date, end_date)
        cat_label = category or "Todas"

        if fmt == "excel":
            rows = []
            for e in expenses:
                rows.append([
                    e.expense_date.strftime("%d/%m/%Y") if e.expense_date else "-",
                    e.category,
                    e.description,
                    e.payment_method,
                    e.currency,
                    round(float(e.amount_usd or 0.0), 2),
                    round(float(e.amount_bs or 0.0), 2),
                ])
            rows.append(["TOTAL GENERAL", f"{len(expenses)} gasto(s)", "", "", "", round(total_usd, 2), round(total_bs, 2)])
            return FinancialReportService._build_excel_workbook(
                cfg.business_info.name,
                "REPORTE DE GASTOS OPERATIVOS",
                f"Período: {period} | Categoría: {cat_label} | Tasa BCV: Bs. {rate:,.2f}",
                ["Fecha", "Categoría", "Descripción", "Método Pago", "Moneda", "Monto (USD)", "Equivalente (Bs.)"],
                rows,
                highlight_rows=[len(rows)],
            )

        buf = io.BytesIO()
        doc = SimpleDocTemplate(buf, pagesize=letter, topMargin=0.55 * inch, bottomMargin=0.55 * inch)
        elements = []
        FinancialReportService._build_pdf_header(
            elements,
            cfg.business_info.name,
            cfg.business_info.rif,
            "REPORTE DE GASTOS OPERATIVOS",
            f"Período: {period}  •  Categoría: {cat_label}  •  Registros: {len(expenses)}",
        )

        rows = [["Fecha", "Categoría", "Descripción", "Método", "Monto (USD)", "Equiv. (Bs.)"]]
        for e in expenses:
            rows.append([
                e.expense_date.strftime("%d/%m/%Y") if e.expense_date else "-",
                e.category[:20],
                e.description[:32],
                (e.payment_method or "-")[:16],
                _fmt_usd(float(e.amount_usd or 0.0)),
                f"Bs. {float(e.amount_bs or 0.0):,.2f}",
            ])
        total_idx = len(rows)
        rows.append(["TOTAL", f"{len(expenses)} reg.", "", "", _fmt_usd(total_usd), f"Bs. {total_bs:,.2f}"])

        elements.append(
            FinancialReportService._styled_table(
                rows,
                [0.82 * inch, 1.25 * inch, 2.05 * inch, 1.05 * inch, 0.95 * inch, 1.08 * inch],
                highlight_rows=[total_idx],
            )
        )
        doc.build(elements)
        return buf.getvalue()

    @staticmethod
    async def generate_cash_sessions_report(
        db: AsyncSession,
        fmt: str = "pdf",
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
    ) -> bytes:
        cfg = await SettingController.get_resolved_config(db)
        q = (
            select(CashSession)
            .options(selectinload(CashSession.user), selectinload(CashSession.movements))
            .order_by(desc(CashSession.opened_at))
        )
        if start_date:
            q = q.where(CashSession.opened_at >= datetime.combine(start_date, time.min))
        if end_date:
            q = q.where(CashSession.opened_at <= datetime.combine(end_date, time.max))
        sessions = (await db.execute(q)).scalars().all()

        summaries = [await CashSessionController.build_summary(db, s) for s in sessions]
        period = _period_label(start_date, end_date)

        if fmt == "excel":
            rows = []
            for sm in summaries:
                rows.append([
                    f"#{sm.id}",
                    sm.username,
                    sm.opened_at.strftime("%d/%m/%Y %H:%M") if sm.opened_at else "-",
                    sm.closed_at.strftime("%d/%m/%Y %H:%M") if sm.closed_at else "Abierta",
                    round(sm.opening_usd, 2),
                    round(sm.sales_cash_usd, 2),
                    round(sm.expected_usd, 2),
                    round(sm.counted_usd, 2) if sm.counted_usd is not None else "-",
                    round(sm.diff_usd, 2) if sm.diff_usd is not None else "-",
                    "Abierta" if sm.status == "open" else "Cerrada",
                ])
            return FinancialReportService._build_excel_workbook(
                cfg.business_info.name,
                "REPORTE DE ARQUEOS DE CAJA (TURNOS)",
                f"Período: {period} | Turnos: {len(summaries)}",
                ["Turno", "Cajero", "Apertura", "Cierre", "Inicial ($)", "Ventas Ef. ($)", "Esperado ($)", "Contado ($)", "Dif. ($)", "Estado"],
                rows,
                highlight_rows=[],
            )

        buf = io.BytesIO()
        doc = SimpleDocTemplate(buf, pagesize=letter, topMargin=0.55 * inch, bottomMargin=0.55 * inch)
        elements = []
        FinancialReportService._build_pdf_header(
            elements,
            cfg.business_info.name,
            cfg.business_info.rif,
            "REPORTE DE ARQUEOS DE CAJA (TURNOS)",
            f"Período: {period}  •  Total de Turnos: {len(summaries)}",
        )

        rows = [["Turno", "Cajero", "Apertura", "Inicial ($)", "Ventas Ef. ($)", "Esperado ($)", "Contado ($)", "Dif. ($)", "Estado"]]
        for sm in summaries:
            rows.append([
                f"#{sm.id}",
                sm.username[:14],
                sm.opened_at.strftime("%d/%m %H:%M") if sm.opened_at else "-",
                _fmt_usd(sm.opening_usd),
                _fmt_usd(sm.sales_cash_usd),
                _fmt_usd(sm.expected_usd),
                _fmt_usd(sm.counted_usd) if sm.counted_usd is not None else "-",
                f"{sm.diff_usd:+.2f}" if sm.diff_usd is not None else "-",
                "Abierta" if sm.status == "open" else "Cerrada",
            ])

        elements.append(
            FinancialReportService._styled_table(
                rows,
                [0.5 * inch, 0.9 * inch, 0.9 * inch, 0.78 * inch, 0.85 * inch, 0.85 * inch, 0.82 * inch, 0.72 * inch, 0.68 * inch],
                highlight_rows=[],
            )
        )
        doc.build(elements)
        return buf.getvalue()
