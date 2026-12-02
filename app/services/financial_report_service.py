import io
from datetime import date, datetime, time
from typing import Any, Dict, Optional

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.controllers.setting_controller import SettingController
from app.models.credit import CreditAccount, CreditPayment
from app.models.delivery import Delivery
from app.models.exchange_rate import ExchangeRate
from app.models.expense import Expense
from app.models.payment import Payment
from app.models.product import Product
from app.models.purchase_item import PurchaseItem
from app.models.purchase_order import PurchaseOrder, PurchaseStatus
from app.models.sale import Sale, SaleStatus
from app.models.sale_exchange import SaleExchange, SaleExchangeItemIn, SaleExchangeItemOut
from app.models.sale_item import SaleItem
from app.models.sale_return import SaleReturn, SaleReturnItem


def _fmt_usd(val: float) -> str:
    return f"${val:,.2f}"


def _fmt_bs(val_usd: float, bcv_rate: float) -> str:
    bs = val_usd * bcv_rate
    formatted = f"{bs:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"Bs. {formatted}"


def _date_range_bounds(start_date: Optional[date], end_date: Optional[date]):
    start_dt = datetime.combine(start_date, time.min) if start_date else None
    end_dt = datetime.combine(end_date, time.max) if end_date else None
    return start_dt, end_dt


def _period_label(start_date: Optional[date], end_date: Optional[date]) -> str:
    if start_date and end_date:
        return f"Del {start_date.strftime('%d/%m/%Y')} al {end_date.strftime('%d/%m/%Y')}"
    if start_date:
        return f"Desde el {start_date.strftime('%d/%m/%Y')}"
    if end_date:
        return f"Hasta el {end_date.strftime('%d/%m/%Y')}"
    return "Histórico Completo"


class FinancialReportService:
    @staticmethod
    async def _get_bcv_rate(db: AsyncSession) -> float:
        res = await db.execute(
            select(ExchangeRate)
            .where(ExchangeRate.currency == "BCV")
            .order_by(desc(ExchangeRate.fetched_at))
            .limit(1)
        )
        row = res.scalars().first()
        return float(row.rate) if row and row.rate else 1.0

    @staticmethod
    async def compute_income_statement(
        db: AsyncSession, start_date: Optional[date] = None, end_date: Optional[date] = None
    ) -> Dict[str, Any]:
        start_dt, end_dt = _date_range_bounds(start_date, end_date)
        bcv_rate = await FinancialReportService._get_bcv_rate(db)

        q_sales = (
            select(Sale)
            .where(Sale.status != SaleStatus.CANCELLED)
            .options(selectinload(Sale.items).selectinload(SaleItem.product))
        )
        if start_dt:
            q_sales = q_sales.where(Sale.created_at >= start_dt)
        if end_dt:
            q_sales = q_sales.where(Sale.created_at <= end_dt)

        sales = (await db.execute(q_sales)).scalars().all()
        sale_ids = [s.id for s in sales]

        gross_sales_no_tax = 0.0
        total_tax = 0.0
        delivery_income = 0.0
        cost_of_sales = 0.0

        for s in sales:
            tax = float(s.total_tax_usd or 0.0)
            deliv = float(s.delivery_amount_usd or 0.0)
            gross_sales_no_tax += max(0.0, float(s.total_amount_usd or 0.0) - tax - deliv)
            total_tax += tax
            delivery_income += deliv

            for item in s.items:
                if item.product:
                    cost_of_sales += float(item.product.cost_price or 0.0) * int(item.quantity or 0)

        returns_total = 0.0
        exchanges_diff = 0.0
        if sale_ids:
            q_ret = (
                select(SaleReturn)
                .where(SaleReturn.sale_id.in_(sale_ids))
                .options(selectinload(SaleReturn.items).selectinload(SaleReturnItem.product))
            )
            for r in (await db.execute(q_ret)).scalars().all():
                returns_total += float(r.total_refund_usd or 0.0)
                for ri in r.items:
                    c = float(ri.product.cost_price or 0.0) if ri.product else 0.0
                    cost_of_sales -= c * int(ri.quantity or 0)

            q_ex = (
                select(SaleExchange)
                .where(SaleExchange.sale_id.in_(sale_ids))
                .options(
                    selectinload(SaleExchange.items_out).selectinload(SaleExchangeItemOut.product),
                    selectinload(SaleExchange.items_in).selectinload(SaleExchangeItemIn.product),
                )
            )
            for ex in (await db.execute(q_ex)).scalars().all():
                exchanges_diff += float(ex.total_difference_usd or 0.0)
                for io_item in ex.items_out:
                    c = float(io_item.product.cost_price or 0.0) if io_item.product else 0.0
                    cost_of_sales -= c * int(io_item.quantity or 0)
                for ii_item in ex.items_in:
                    c = float(ii_item.product.cost_price or 0.0) if ii_item.product else 0.0
                    cost_of_sales += c * int(ii_item.quantity or 0)

        cost_of_sales = max(0.0, cost_of_sales)
        net_sales = gross_sales_no_tax - returns_total + exchanges_diff
        gross_profit = net_sales - cost_of_sales
        gross_margin_pct = (gross_profit / net_sales * 100.0) if net_sales > 0 else 0.0

        # Gastos Operativos del período
        q_exp = select(Expense)
        if start_date:
            q_exp = q_exp.where(Expense.expense_date >= start_date)
        if end_date:
            q_exp = q_exp.where(Expense.expense_date <= end_date)
        operating_expenses = sum(float(e.amount_usd or 0.0) for e in (await db.execute(q_exp)).scalars().all())

        # Comisiones / Gastos de Envíos (Delivery) manuales y de ventas
        q_del = select(Delivery).where(Delivery.status != "cancelled", Delivery.cost_usd > 0)
        if start_dt:
            q_del = q_del.where(Delivery.created_at >= start_dt)
        if end_dt:
            q_del = q_del.where(Delivery.created_at <= end_dt)
        delivery_expenses = sum(float(d.cost_usd or 0.0) for d in (await db.execute(q_del)).scalars().all())
        operating_expenses += delivery_expenses

        operating_result = gross_profit + delivery_income - operating_expenses

        return {
            "period": _period_label(start_date, end_date),
            "bcv_rate": bcv_rate,
            "sales_count": len(sales),
            "gross_sales": gross_sales_no_tax,
            "returns_total": returns_total,
            "exchanges_diff": exchanges_diff,
            "net_sales": net_sales,
            "cost_of_sales": cost_of_sales,
            "gross_profit": gross_profit,
            "gross_margin_pct": gross_margin_pct,
            "delivery_income": delivery_income,
            "operating_expenses": operating_expenses,
            "operating_result": operating_result,
            "total_tax": total_tax,
        }

    @staticmethod
    async def compute_balance_sheet(
        db: AsyncSession, end_date: Optional[date] = None
    ) -> Dict[str, Any]:
        _, end_dt = _date_range_bounds(None, end_date)
        bcv_rate = await FinancialReportService._get_bcv_rate(db)

        # 1. Inventario actual (al costo y a precio venta)
        products = (await db.execute(select(Product))).scalars().all()
        inventory_cost_value = 0.0
        inventory_retail_value = 0.0
        total_units = 0
        for p in products:
            qty = max(0, int(p.stock_quantity or 0))
            total_units += qty
            inventory_cost_value += qty * float(p.cost_price or 0.0)
            inventory_retail_value += qty * float(p.price_usd or 0.0)

        # 2. Liquidez acumulada (Ingresos cobrados - Compras completadas - Reembolsos)
        q_pay = select(Payment).join(Sale).where(Sale.status != SaleStatus.CANCELLED)
        if end_dt:
            q_pay = q_pay.where(Sale.created_at <= end_dt)
        payments = (await db.execute(q_pay)).scalars().all()
        total_collected = sum(float(p.amount_usd_equivalent or 0.0) for p in payments)

        q_cp = select(CreditPayment)
        if end_dt:
            q_cp = q_cp.where(CreditPayment.created_at <= end_dt)
        credit_payments = (await db.execute(q_cp)).scalars().all()
        total_collected += sum(float(cp.amount_usd or 0.0) for cp in credit_payments)

        q_cred = select(CreditAccount).where(CreditAccount.status != "paid")
        if end_dt:
            q_cred = q_cred.where(CreditAccount.created_at <= end_dt)
        accounts_receivable = sum(float(c.balance_usd or 0.0) for c in (await db.execute(q_cred)).scalars().all())

        q_ret = select(SaleReturn)
        if end_dt:
            q_ret = q_ret.where(SaleReturn.created_at <= end_dt)
        total_refunded = sum(float(r.total_refund_usd or 0.0) for r in (await db.execute(q_ret)).scalars().all())

        q_po = select(PurchaseOrder).options(selectinload(PurchaseOrder.items))
        if end_dt:
            q_po = q_po.where(PurchaseOrder.created_at <= end_dt)
        orders = (await db.execute(q_po)).scalars().all()

        completed_purchases_cash = 0.0
        accounts_payable = 0.0

        for po in orders:
            if po.status == PurchaseStatus.CANCELLED:
                continue
            po_received_val = sum(
                int(it.received_quantity or 0) * float(it.cost_price or 0.0)
                for it in po.items
            )
            po_requested_val = sum(
                int(it.requested_quantity or 0) * float(it.cost_price or 0.0)
                for it in po.items
            )
            if po.status == PurchaseStatus.COMPLETED:
                completed_purchases_cash += po_received_val if po_received_val > 0 else po_requested_val
            elif po.status in (PurchaseStatus.SENT, PurchaseStatus.PARTIALLY_RECEIVED, PurchaseStatus.DRAFT):
                accounts_payable += po_requested_val

        q_exp = select(Expense)
        if end_date:
            q_exp = q_exp.where(Expense.expense_date <= end_date)
        total_expenses = sum(float(e.amount_usd or 0.0) for e in (await db.execute(q_exp)).scalars().all())

        q_del = select(Delivery).where(Delivery.status != "cancelled", Delivery.cost_usd > 0)
        if end_dt:
            q_del = q_del.where(Delivery.created_at <= end_dt)
        total_delivery_expenses = sum(float(d.cost_usd or 0.0) for d in (await db.execute(q_del)).scalars().all())

        cash_and_banks = total_collected - completed_purchases_cash - total_refunded - total_expenses - total_delivery_expenses

        # 3. IVA recaudado (pasivo fiscal referencial)
        q_sales_tax = select(Sale).where(Sale.status != SaleStatus.CANCELLED)
        if end_dt:
            q_sales_tax = q_sales_tax.where(Sale.created_at <= end_dt)
        tax_liability = sum(float(s.total_tax_usd or 0.0) for s in (await db.execute(q_sales_tax)).scalars().all())

        total_assets = cash_and_banks + inventory_cost_value + accounts_receivable
        total_liabilities = accounts_payable + tax_liability
        net_equity = total_assets - total_liabilities

        return {
            "cutoff_date": (end_date or date.today()).strftime("%d/%m/%Y"),
            "bcv_rate": bcv_rate,
            "cash_and_banks": cash_and_banks,
            "inventory_cost_value": inventory_cost_value,
            "accounts_receivable": accounts_receivable,
            "inventory_retail_value": inventory_retail_value,
            "potential_inventory_profit": max(0.0, inventory_retail_value - inventory_cost_value),
            "total_units": total_units,
            "total_assets": total_assets,
            "accounts_payable": accounts_payable,
            "tax_liability": tax_liability,
            "total_liabilities": total_liabilities,
            "net_equity": net_equity,
        }

    @staticmethod
    async def compute_cash_flow(
        db: AsyncSession, start_date: Optional[date] = None, end_date: Optional[date] = None
    ) -> Dict[str, Any]:
        start_dt, end_dt = _date_range_bounds(start_date, end_date)
        bcv_rate = await FinancialReportService._get_bcv_rate(db)

        q_pay = select(Payment).join(Sale).where(Sale.status != SaleStatus.CANCELLED)
        if start_dt:
            q_pay = q_pay.where(Sale.created_at >= start_dt)
        if end_dt:
            q_pay = q_pay.where(Sale.created_at <= end_dt)
        payments = (await db.execute(q_pay)).scalars().all()

        by_method: Dict[str, Dict[str, Any]] = {}
        total_inflows = 0.0
        for p in payments:
            m = (p.method or "Otro").replace("_", " ").title()
            eq = float(p.amount_usd_equivalent or 0.0)
            total_inflows += eq
            if m not in by_method:
                by_method[m] = {"method": m, "count": 0, "usd": 0.0}
            by_method[m]["count"] += 1
            by_method[m]["usd"] += eq

        q_cp = select(CreditPayment)
        if start_dt:
            q_cp = q_cp.where(CreditPayment.created_at >= start_dt)
        if end_dt:
            q_cp = q_cp.where(CreditPayment.created_at <= end_dt)
        for cp in (await db.execute(q_cp)).scalars().all():
            m = f"{(cp.payment_method or 'Otro').replace('_', ' ').title()} (Abonos Fiado)"
            eq = float(cp.amount_usd or 0.0)
            total_inflows += eq
            if m not in by_method:
                by_method[m] = {"method": m, "count": 0, "usd": 0.0}
            by_method[m]["count"] += 1
            by_method[m]["usd"] += eq

        inflow_rows = sorted(by_method.values(), key=lambda x: x["usd"], reverse=True)

        # Salidas: Compras completadas + Reembolsos
        q_po = (
            select(PurchaseOrder)
            .where(PurchaseOrder.status.in_([PurchaseStatus.COMPLETED, PurchaseStatus.PARTIALLY_RECEIVED]))
            .options(selectinload(PurchaseOrder.items))
        )
        if start_dt:
            q_po = q_po.where(PurchaseOrder.created_at >= start_dt)
        if end_dt:
            q_po = q_po.where(PurchaseOrder.created_at <= end_dt)
        purchases_out = 0.0
        for po in (await db.execute(q_po)).scalars().all():
            for it in po.items:
                qty = int(it.received_quantity or 0) or int(it.requested_quantity or 0)
                purchases_out += qty * float(it.cost_price or 0.0)

        q_ret = select(SaleReturn)
        if start_dt:
            q_ret = q_ret.where(SaleReturn.created_at >= start_dt)
        if end_dt:
            q_ret = q_ret.where(SaleReturn.created_at <= end_dt)
        refunds_out = sum(float(r.total_refund_usd or 0.0) for r in (await db.execute(q_ret)).scalars().all())

        q_exp = select(Expense)
        if start_date:
            q_exp = q_exp.where(Expense.expense_date >= start_date)
        if end_date:
            q_exp = q_exp.where(Expense.expense_date <= end_date)
        expenses_out = sum(float(e.amount_usd or 0.0) for e in (await db.execute(q_exp)).scalars().all())

        q_del = select(Delivery).where(Delivery.status != "cancelled", Delivery.cost_usd > 0)
        if start_dt:
            q_del = q_del.where(Delivery.created_at >= start_dt)
        if end_dt:
            q_del = q_del.where(Delivery.created_at <= end_dt)
        deliveries_out = sum(float(d.cost_usd or 0.0) for d in (await db.execute(q_del)).scalars().all())

        total_outflows = purchases_out + refunds_out + expenses_out + deliveries_out
        net_cash_flow = total_inflows - total_outflows

        return {
            "period": _period_label(start_date, end_date),
            "bcv_rate": bcv_rate,
            "inflow_rows": inflow_rows,
            "total_inflows": total_inflows,
            "purchases_out": purchases_out,
            "refunds_out": refunds_out,
            "expenses_out": expenses_out,
            "deliveries_out": deliveries_out,
            "total_outflows": total_outflows,
            "net_cash_flow": net_cash_flow,
        }

    @staticmethod
    def _build_pdf_header(elements, biz_name: str, biz_rif: str, title: str, subtitle: str):
        styles = getSampleStyleSheet()
        title_style = ParagraphStyle(
            "FinTitle", parent=styles["Heading1"], fontSize=17, textColor=colors.HexColor("#1E1B4B"), spaceAfter=4
        )
        sub_style = ParagraphStyle(
            "FinSub", parent=styles["Normal"], fontSize=9.5, textColor=colors.HexColor("#475569"), spaceAfter=12
        )
        elements.append(Paragraph(f"<b>{biz_name.upper()}</b>  |  RIF: {biz_rif}", sub_style))
        elements.append(Paragraph(title, title_style))
        elements.append(Paragraph(subtitle, sub_style))

    @staticmethod
    def _styled_table(rows, col_widths, highlight_rows=None):
        highlight_rows = highlight_rows or []
        t = Table(rows, colWidths=col_widths)
        cmds = [
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#312E81")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, 0), 9.5),
            ("BOTTOMPADDING", (0, 0), (-1, 0), 8),
            ("TOPPADDING", (0, 0), (-1, 0), 8),
            ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
            ("FONTSIZE", (0, 1), (-1, -1), 9),
            ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
            ("TOPPADDING", (0, 1), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 1), (-1, -1), 6),
        ]
        for r_idx in highlight_rows:
            cmds.append(("BACKGROUND", (0, r_idx), (-1, r_idx), colors.HexColor("#EEF2FF")))
            cmds.append(("FONTNAME", (0, r_idx), (-1, r_idx), "Helvetica-Bold"))
            cmds.append(("TEXTCOLOR", (0, r_idx), (-1, r_idx), colors.HexColor("#1E1B4B")))
        t.setStyle(TableStyle(cmds))
        return t

    @staticmethod
    def _note_box(elements, text: str):
        styles = getSampleStyleSheet()
        note_style = ParagraphStyle(
            "FinNote",
            parent=styles["Normal"],
            fontSize=8.5,
            leading=12,
            textColor=colors.HexColor("#334155"),
            backColor=colors.HexColor("#F1F5F9"),
            borderPadding=10,
        )
        elements.append(Spacer(1, 14))
        elements.append(Paragraph(text, note_style))

    @staticmethod
    async def generate_income_statement_pdf(
        db: AsyncSession, start_date: Optional[date], end_date: Optional[date]
    ) -> bytes:
        data = await FinancialReportService.compute_income_statement(db, start_date, end_date)
        cfg = await SettingController.get_resolved_config(db)
        rate = data["bcv_rate"]

        buf = io.BytesIO()
        doc = SimpleDocTemplate(buf, pagesize=letter, topMargin=0.6 * inch, bottomMargin=0.6 * inch)
        elements = []
        FinancialReportService._build_pdf_header(
            elements,
            cfg.business_info.name,
            cfg.business_info.rif,
            "ESTADO DE RESULTADOS (GANANCIAS Y PÉRDIDAS)",
            f"Período: {data['period']}  •  Tasa BCV ref: Bs. {rate:,.2f}  •  Ventas analizadas: {data['sales_count']}",
        )

        rows = [
            ["Concepto Financiero", "Monto (USD)", "Equivalente (Bs.)"],
            ["(+) Ingresos Brutos por Ventas (sin IVA)", _fmt_usd(data["gross_sales"]), _fmt_bs(data["gross_sales"], rate)],
            ["(-) Devoluciones y Notas de Crédito", f"-{_fmt_usd(data['returns_total'])}", f"-{_fmt_bs(data['returns_total'], rate)}"],
            ["(+/-) Ajustes por Cambios de Productos", _fmt_usd(data["exchanges_diff"]), _fmt_bs(data["exchanges_diff"], rate)],
            ["(=) VENTAS NETAS", _fmt_usd(data["net_sales"]), _fmt_bs(data["net_sales"], rate)],
            ["(-) Costo de la Mercancía Vendida", f"-{_fmt_usd(data['cost_of_sales'])}", f"-{_fmt_bs(data['cost_of_sales'], rate)}"],
            [f"(=) UTILIDAD BRUTA EN VENTAS ({data['gross_margin_pct']:.1f}%)", _fmt_usd(data["gross_profit"]), _fmt_bs(data["gross_profit"], rate)],
            ["(+) Otros Ingresos (Fletes / Delivery)", _fmt_usd(data["delivery_income"]), _fmt_bs(data["delivery_income"], rate)],
            ["(-) Gastos Operativos (Alquiler, Servicios, Nómina...)", f"-{_fmt_usd(data['operating_expenses'])}", f"-{_fmt_bs(data['operating_expenses'], rate)}"],
            ["(=) UTILIDAD NETA REAL DEL PERÍODO", _fmt_usd(data["operating_result"]), _fmt_bs(data["operating_result"], rate)],
            ["(Info) IVA Recaudado en el Período (No es ganancia)", _fmt_usd(data["total_tax"]), _fmt_bs(data["total_tax"], rate)],
        ]

        elements.append(FinancialReportService._styled_table(rows, [3.3 * inch, 1.7 * inch, 2.0 * inch], highlight_rows=[4, 6, 9]))
        FinancialReportService._note_box(
            elements,
            "<b>¿Cómo leer este reporte?</b><br/>"
            "• <b>Ventas Netas:</b> Lo que realmente vendiste después de restar devoluciones.<br/>"
            "• <b>Costo de Mercancía:</b> Lo que te costó comprar los productos que vendiste (necesario para reponer tu inventario).<br/>"
            "• <b>Resultado Neto Operativo:</b> Es la ganancia real aproximada que dejó tu operación en este período.",
        )
        doc.build(elements)
        return buf.getvalue()

    @staticmethod
    async def generate_balance_sheet_pdf(db: AsyncSession, end_date: Optional[date]) -> bytes:
        data = await FinancialReportService.compute_balance_sheet(db, end_date)
        cfg = await SettingController.get_resolved_config(db)
        rate = data["bcv_rate"]

        buf = io.BytesIO()
        doc = SimpleDocTemplate(buf, pagesize=letter, topMargin=0.6 * inch, bottomMargin=0.6 * inch)
        elements = []
        FinancialReportService._build_pdf_header(
            elements,
            cfg.business_info.name,
            cfg.business_info.rif,
            "BALANCE GENERAL SIMPLIFICADO",
            f"Fecha de Corte: {data['cutoff_date']}  •  Tasa BCV ref: Bs. {rate:,.2f}  •  Unidades en Stock: {data['total_units']:,}",
        )

        rows = [
            ["Cuenta / Rubro Contable", "Monto (USD)", "Equivalente (Bs.)"],
            ["ACTIVOS (Lo que el negocio posee)", "", ""],
            ["  Caja y Bancos (Liquidez Neta Acumulada)", _fmt_usd(data["cash_and_banks"]), _fmt_bs(data["cash_and_banks"], rate)],
            ["  Inventario de Mercancía (Valorado al Costo)", _fmt_usd(data["inventory_cost_value"]), _fmt_bs(data["inventory_cost_value"], rate)],
            ["  Cuentas por Cobrar a Clientes (Fiado)", _fmt_usd(data["accounts_receivable"]), _fmt_bs(data["accounts_receivable"], rate)],
            ["TOTAL ACTIVOS", _fmt_usd(data["total_assets"]), _fmt_bs(data["total_assets"], rate)],
            ["PASIVOS (Compromisos y Obligaciones)", "", ""],
            ["  Cuentas por Pagar a Proveedores (Órdenes abiertas)", _fmt_usd(data["accounts_payable"]), _fmt_bs(data["accounts_payable"], rate)],
            ["  IVA Débito Fiscal Acumulado (Referencial)", _fmt_usd(data["tax_liability"]), _fmt_bs(data["tax_liability"], rate)],
            ["TOTAL PASIVOS", _fmt_usd(data["total_liabilities"]), _fmt_bs(data["total_liabilities"], rate)],
            ["PATRIMONIO NETO (Activos - Pasivos)", _fmt_usd(data["net_equity"]), _fmt_bs(data["net_equity"], rate)],
            ["(Ref.) Valor Comercial del Inventario Actual", _fmt_usd(data["inventory_retail_value"]), _fmt_bs(data["inventory_retail_value"], rate)],
        ]

        elements.append(FinancialReportService._styled_table(rows, [3.3 * inch, 1.7 * inch, 2.0 * inch], highlight_rows=[1, 5, 6, 9, 10]))
        FinancialReportService._note_box(
            elements,
            "<b>¿Cómo leer tu Balance General?</b><br/>"
            "• <b>Activos:</b> Suma de tu dinero disponible más lo que vale tu mercancía actual al costo.<br/>"
            "• <b>Pasivos:</b> Pedidos pendientes por pagar a proveedores e impuestos recaudados.<br/>"
            "• <b>Patrimonio Neto:</b> Lo que realmente vale tu negocio libre de deudas.",
        )
        doc.build(elements)
        return buf.getvalue()

    @staticmethod
    async def generate_cash_flow_pdf(
        db: AsyncSession, start_date: Optional[date], end_date: Optional[date]
    ) -> bytes:
        data = await FinancialReportService.compute_cash_flow(db, start_date, end_date)
        cfg = await SettingController.get_resolved_config(db)
        rate = data["bcv_rate"]

        buf = io.BytesIO()
        doc = SimpleDocTemplate(buf, pagesize=letter, topMargin=0.6 * inch, bottomMargin=0.6 * inch)
        elements = []
        FinancialReportService._build_pdf_header(
            elements,
            cfg.business_info.name,
            cfg.business_info.rif,
            "ESTADO DE FLUJO DE EFECTIVO",
            f"Período: {data['period']}  •  Tasa BCV ref: Bs. {rate:,.2f}",
        )

        rows = [["Concepto / Canal de Dinero", "Operaciones", "Monto (USD)", "Equivalente (Bs.)"]]
        rows.append(["ENTRADAS DE EFECTIVO (Cobros por Método)", "", "", ""])
        for r in data["inflow_rows"]:
            rows.append([f"  {r['method']}", str(r["count"]), _fmt_usd(r["usd"]), _fmt_bs(r["usd"], rate)])
        total_in_idx = len(rows)
        rows.append(["TOTAL ENTRADAS DE EFECTIVO", "", _fmt_usd(data["total_inflows"]), _fmt_bs(data["total_inflows"], rate)])

        salidas_hdr_idx = len(rows)
        rows.append(["SALIDAS DE EFECTIVO (Egresos)", "", "", ""])
        rows.append(["  Compras de Mercancía a Proveedores", "-", f"-{_fmt_usd(data['purchases_out'])}", f"-{_fmt_bs(data['purchases_out'], rate)}"])
        rows.append(["  Devoluciones / Reembolsos a Clientes", "-", f"-{_fmt_usd(data['refunds_out'])}", f"-{_fmt_bs(data['refunds_out'], rate)}"])
        rows.append(["  Gastos Operativos (Alquiler, Servicios, etc.)", "-", f"-{_fmt_usd(data['expenses_out'])}", f"-{_fmt_bs(data['expenses_out'], rate)}"])
        rows.append(["  Comisiones / Envíos (Delivery)", "-", f"-{_fmt_usd(data['deliveries_out'])}", f"-{_fmt_bs(data['deliveries_out'], rate)}"])
        total_out_idx = len(rows)
        rows.append(["TOTAL SALIDAS DE EFECTIVO", "", f"-{_fmt_usd(data['total_outflows'])}", f"-{_fmt_bs(data['total_outflows'], rate)}"])

        net_idx = len(rows)
        rows.append(["FLUJO NETO DE EFECTIVO (Entradas - Salidas)", "", _fmt_usd(data["net_cash_flow"]), _fmt_bs(data["net_cash_flow"], rate)])

        elements.append(
            FinancialReportService._styled_table(
                rows,
                [2.8 * inch, 1.0 * inch, 1.5 * inch, 1.7 * inch],
                highlight_rows=[1, total_in_idx, salidas_hdr_idx, total_out_idx, net_idx],
            )
        )
        FinancialReportService._note_box(
            elements,
            "<b>¿Cómo leer tu Flujo de Efectivo?</b><br/>"
            "Muestra exactamente por qué canales entró tu dinero (Efectivo, Pago Móvil, Zelle, Binance, etc.) "
            "y cuánto salió para reponer mercancía o reembolsos. Un flujo positivo significa que entró más dinero del que salió.",
        )
        doc.build(elements)
        return buf.getvalue()

    @staticmethod
    def _build_excel_workbook(biz_name: str, title: str, subtitle: str, headers: list, data_rows: list, highlight_rows: list) -> bytes:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Reporte Financiero"

        header_fill = PatternFill(start_color="312E81", end_color="312E81", fill_type="solid")
        highlight_fill = PatternFill(start_color="EEF2FF", end_color="EEF2FF", fill_type="solid")
        thin_border = Border(
            left=Side(style="thin", color="CBD5E1"),
            right=Side(style="thin", color="CBD5E1"),
            top=Side(style="thin", color="CBD5E1"),
            bottom=Side(style="thin", color="CBD5E1"),
        )

        ws["A1"] = biz_name.upper()
        ws["A1"].font = Font(bold=True, size=13, color="1E1B4B")
        ws["A2"] = title
        ws["A2"].font = Font(bold=True, size=11, color="4F46E5")
        ws["A3"] = subtitle
        ws["A3"].font = Font(size=9.5, color="64748B")

        start_row = 5
        for col_idx, h in enumerate(headers, start=1):
            cell = ws.cell(row=start_row, column=col_idx, value=h)
            cell.fill = header_fill
            cell.font = Font(bold=True, color="FFFFFF", size=10)
            cell.alignment = Alignment(horizontal="right" if col_idx > 1 else "left", vertical="center")
            cell.border = thin_border

        for r_offset, row_vals in enumerate(data_rows, start=1):
            r_num = start_row + r_offset
            is_hl = r_offset in highlight_rows
            for col_idx, val in enumerate(row_vals, start=1):
                cell = ws.cell(row=r_num, column=col_idx, value=val)
                cell.border = thin_border
                if col_idx > 1:
                    cell.alignment = Alignment(horizontal="right")
                if is_hl:
                    cell.fill = highlight_fill
                    cell.font = Font(bold=True, color="1E1B4B")

        for col_idx in range(1, len(headers) + 1):
            max_len = max(
                len(str(ws.cell(row=r, column=col_idx).value or ""))
                for r in range(start_row, start_row + len(data_rows) + 1)
            )
            ws.column_dimensions[get_column_letter(col_idx)].width = max(max_len + 5, 18)

        out = io.BytesIO()
        wb.save(out)
        return out.getvalue()

    @staticmethod
    async def generate_income_statement_excel(
        db: AsyncSession, start_date: Optional[date], end_date: Optional[date]
    ) -> bytes:
        data = await FinancialReportService.compute_income_statement(db, start_date, end_date)
        cfg = await SettingController.get_resolved_config(db)
        rate = data["bcv_rate"]
        rows = [
            ["(+) Ingresos Brutos por Ventas (sin IVA)", round(data["gross_sales"], 2), round(data["gross_sales"] * rate, 2)],
            ["(-) Devoluciones y Notas de Crédito", round(-data["returns_total"], 2), round(-data["returns_total"] * rate, 2)],
            ["(+/-) Ajustes por Cambios de Productos", round(data["exchanges_diff"], 2), round(data["exchanges_diff"] * rate, 2)],
            ["(=) VENTAS NETAS", round(data["net_sales"], 2), round(data["net_sales"] * rate, 2)],
            ["(-) Costo de la Mercancía Vendida", round(-data["cost_of_sales"], 2), round(-data["cost_of_sales"] * rate, 2)],
            [f"(=) UTILIDAD BRUTA EN VENTAS ({data['gross_margin_pct']:.1f}%)", round(data["gross_profit"], 2), round(data["gross_profit"] * rate, 2)],
            ["(+) Otros Ingresos (Fletes / Delivery)", round(data["delivery_income"], 2), round(data["delivery_income"] * rate, 2)],
            ["(-) Gastos Operativos", round(-data["operating_expenses"], 2), round(-data["operating_expenses"] * rate, 2)],
            ["(=) UTILIDAD NETA REAL DEL PERÍODO", round(data["operating_result"], 2), round(data["operating_result"] * rate, 2)],
            ["(Info) IVA Recaudado en el Período", round(data["total_tax"], 2), round(data["total_tax"] * rate, 2)],
        ]
        return FinancialReportService._build_excel_workbook(
            cfg.business_info.name,
            "ESTADO DE RESULTADOS",
            f"Período: {data['period']} | Tasa BCV: Bs. {rate:,.2f}",
            ["Concepto Financiero", "Monto (USD)", "Equivalente (Bs.)"],
            rows,
            highlight_rows=[4, 6, 9],
        )

    @staticmethod
    async def generate_balance_sheet_excel(db: AsyncSession, end_date: Optional[date]) -> bytes:
        data = await FinancialReportService.compute_balance_sheet(db, end_date)
        cfg = await SettingController.get_resolved_config(db)
        rate = data["bcv_rate"]
        rows = [
            ["ACTIVOS", "", ""],
            ["Caja y Bancos (Liquidez Neta)", round(data["cash_and_banks"], 2), round(data["cash_and_banks"] * rate, 2)],
            ["Inventario de Mercancía (al Costo)", round(data["inventory_cost_value"], 2), round(data["inventory_cost_value"] * rate, 2)],
            ["Cuentas por Cobrar (Fiado)", round(data["accounts_receivable"], 2), round(data["accounts_receivable"] * rate, 2)],
            ["TOTAL ACTIVOS", round(data["total_assets"], 2), round(data["total_assets"] * rate, 2)],
            ["PASIVOS", "", ""],
            ["Cuentas por Pagar a Proveedores", round(data["accounts_payable"], 2), round(data["accounts_payable"] * rate, 2)],
            ["IVA Débito Fiscal Acumulado", round(data["tax_liability"], 2), round(data["tax_liability"] * rate, 2)],
            ["TOTAL PASIVOS", round(data["total_liabilities"], 2), round(data["total_liabilities"] * rate, 2)],
            ["PATRIMONIO NETO (Activos - Pasivos)", round(data["net_equity"], 2), round(data["net_equity"] * rate, 2)],
            ["(Ref.) Valor Comercial del Inventario", round(data["inventory_retail_value"], 2), round(data["inventory_retail_value"] * rate, 2)],
        ]
        return FinancialReportService._build_excel_workbook(
            cfg.business_info.name,
            "BALANCE GENERAL SIMPLIFICADO",
            f"Fecha de Corte: {data['cutoff_date']} | Tasa BCV: Bs. {rate:,.2f}",
            ["Cuenta / Rubro", "Monto (USD)", "Equivalente (Bs.)"],
            rows,
            highlight_rows=[1, 5, 6, 9, 10],
        )

    @staticmethod
    async def generate_cash_flow_excel(
        db: AsyncSession, start_date: Optional[date], end_date: Optional[date]
    ) -> bytes:
        data = await FinancialReportService.compute_cash_flow(db, start_date, end_date)
        cfg = await SettingController.get_resolved_config(db)
        rate = data["bcv_rate"]
        rows = [["ENTRADAS DE EFECTIVO", "", "", ""]]
        hl = [1]
        for r in data["inflow_rows"]:
            rows.append([r["method"], r["count"], round(r["usd"], 2), round(r["usd"] * rate, 2)])
        hl.append(len(rows) + 1)
        rows.append(["TOTAL ENTRADAS", "", round(data["total_inflows"], 2), round(data["total_inflows"] * rate, 2)])
        hl.append(len(rows) + 1)
        rows.append(["SALIDAS DE EFECTIVO", "", "", ""])
        rows.append(["Compras a Proveedores", "-", round(-data["purchases_out"], 2), round(-data["purchases_out"] * rate, 2)])
        rows.append(["Devoluciones / Reembolsos", "-", round(-data["refunds_out"], 2), round(-data["refunds_out"] * rate, 2)])
        rows.append(["Gastos Operativos", "-", round(-data["expenses_out"], 2), round(-data["expenses_out"] * rate, 2)])
        rows.append(["Comisiones / Envíos (Delivery)", "-", round(-data["deliveries_out"], 2), round(-data["deliveries_out"] * rate, 2)])
        hl.append(len(rows) + 1)
        rows.append(["TOTAL SALIDAS", "", round(-data["total_outflows"], 2), round(-data["total_outflows"] * rate, 2)])
        hl.append(len(rows) + 1)
        rows.append(["FLUJO NETO DE EFECTIVO", "", round(data["net_cash_flow"], 2), round(data["net_cash_flow"] * rate, 2)])

        return FinancialReportService._build_excel_workbook(
            cfg.business_info.name,
            "ESTADO DE FLUJO DE EFECTIVO",
            f"Período: {data['period']} | Tasa BCV: Bs. {rate:,.2f}",
            ["Concepto / Método", "Operaciones", "Monto (USD)", "Equivalente (Bs.)"],
            rows,
            highlight_rows=hl,
        )
