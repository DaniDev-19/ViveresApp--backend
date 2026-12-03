from app.core.config import settings
from fastapi import APIRouter, Depends, Response, Query
from sqlalchemy import select, func, cast, Date, desc, asc, case
from sqlalchemy.orm import selectinload, joinedload
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.session import get_db
from app.models.sale import Sale
from app.models.sale_item import SaleItem
from app.models.payment import Payment
from app.models.user import User, UserRole
from app.api import deps
from app.models.customer import Customer
from app.models.product import Product
from app.services.report_service import report_service
from app.controllers.setting_controller import SettingController
from datetime import date, datetime
from typing import Optional
import io
import qrcode
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import ImageReader
from reportlab.lib import colors

router = APIRouter()


@router.get("/sales/export")
async def export_sales_report(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    payment_method: Optional[str] = Query(None, description="Filtrar por método de pago"),
    customer_search: Optional[str] = Query(None, description="Filtrar por nombre o cédula del cliente"),
    format: str = Query("pdf", enum=["pdf", "excel"]),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """
    Export detailed sales report.
    """
    from sqlalchemy import or_
    print(f">>> REQUEST RECEIVED: /sales/export format={format} payment_method={payment_method} customer={customer_search}")
    try:
        # 1. Build Query
        query = (
            select(Sale)
            .options(
                joinedload(Sale.customer),
                joinedload(Sale.user),
                selectinload(Sale.items).selectinload(SaleItem.product),
                selectinload(Sale.payments)
            )
            .where(Sale.status.in_(["completed", "credit", "partially_returned", "exchanged", "returned"]))
            .order_by(Sale.created_at.desc())
        )
        
        if start_date:
             query = query.where(func.date(Sale.created_at) >= start_date)
        if end_date:
             query = query.where(func.date(Sale.created_at) <= end_date)
        if payment_method:
             query = query.join(Sale.payments).where(Payment.method == payment_method).distinct()
        if customer_search and customer_search.strip():
             term = f"%{customer_search.strip()}%"
             query = query.join(Sale.customer).where(
                 or_(Customer.name.ilike(term), Customer.cedula.ilike(term))
             )

        print("DEBUG: Executing database query...")
        result = await db.execute(query)
        sales = result.scalars().all()
        print(f"DEBUG: Found {len(sales)} sales to process.")

        from app.models.sale_return import SaleReturn, SaleReturnItem
        from app.models.sale_exchange import SaleExchange, SaleExchangeItemOut, SaleExchangeItemIn
        
        sale_ids = [sale.id for sale in sales]
        returns = []
        exchanges = []
        if sale_ids:
            returns = (await db.execute(select(SaleReturn).where(SaleReturn.sale_id.in_(sale_ids)).options(selectinload(SaleReturn.items).selectinload(SaleReturnItem.product)))).scalars().all()
            exchanges = (await db.execute(select(SaleExchange).where(SaleExchange.sale_id.in_(sale_ids)).options(selectinload(SaleExchange.items_out).selectinload(SaleExchangeItemOut.product), selectinload(SaleExchange.items_in).selectinload(SaleExchangeItemIn.product)))).scalars().all()

        # 2. Transform Data
        sales_data = []
        for sale in sales:
            try:
                # Customer
                customer_name = "Cliente Casual"
                if sale.customer:
                    customer_name = f"{sale.customer.name} ({sale.customer.cedula})"
                
                # Cashier
                cashier_name = sale.user.username if sale.user else "Desconocido"

                # Items & Profit
                items_list = []
                profit_val = 0.0
                if sale.items:
                    for item in sale.items:
                        if item and item.product:
                            items_list.append(f"{item.product.name} (x{item.quantity or 0})")
                            # Profit = (Price - Cost) * Qty
                            cost = item.product.cost_price or 0.0
                            price = item.unit_price_usd or 0.0
                            qty = item.quantity or 0
                            profit_val += (price - cost) * qty
                
                sale_returns = [r for r in returns if r.sale_id == sale.id]
                sale_exchanges = [e for e in exchanges if e.sale_id == sale.id]
                
                net_deduction = 0.0
                for r in sale_returns:
                    net_deduction += r.total_refund_usd or 0.0
                    for r_item in r.items:
                        cost = r_item.product.cost_price if r_item.product else 0.0
                        profit_val -= (r_item.unit_price_usd - cost) * r_item.quantity
                        items_list.append(f"[DEVUELTO] -{r_item.quantity}x {r_item.product_name}")
                        
                for ex in sale_exchanges:
                    net_deduction -= ex.total_difference_usd or 0.0
                    for item_out in ex.items_out:
                        cost = item_out.product.cost_price if item_out.product else 0.0
                        profit_val -= (item_out.unit_price_usd - cost) * item_out.quantity
                        items_list.append(f"[CAMBIO RET] -{item_out.quantity}x {item_out.product_name}")
                    for item_in in ex.items_in:
                        cost = item_in.product.cost_price if item_in.product else 0.0
                        profit_val += (item_in.unit_price_usd - cost) * item_in.quantity
                        items_list.append(f"[CAMBIO ENT] +{item_in.quantity}x {item_in.product_name}")

                items_summary = ", ".join(items_list)
                
                # Delivery & Tax
                delivery_val = getattr(sale, 'delivery_amount_usd', 0.0) or 0.0
                tax_val = getattr(sale, 'total_tax_usd', 0.0) or 0.0
                
                # BS Total
                exchange_rate = 1.0
                if sale.payments:
                    rates = [p.exchange_rate for p in sale.payments if p.exchange_rate and p.exchange_rate > 1.0]
                    if rates:
                        exchange_rate = max(rates)
                
                total_usd = (sale.total_amount_usd or 0.0) - net_deduction
                total_bs = total_usd * exchange_rate

                sales_data.append({
                    "id": sale.id,
                    "date": sale.created_at.strftime("%Y-%m-%d %H:%M") if sale.created_at else "N/A",
                    "customer": customer_name,
                    "cashier": cashier_name,
                    "items": items_summary,
                    "delivery": delivery_val,
                    "tax": tax_val,
                    "profit": profit_val,
                    "total_bs": total_bs,
                    "total": total_usd,
                    "status": "Completado" if sale.status == "completed" else "A Crédito (Fiado)" if sale.status == "credit" else "Dev. Parcial" if sale.status == "partially_returned" else "Cambiada" if sale.status == "exchanged" else "Devuelta"
                })
            except Exception as e_inner:
                print(f"DEBUG: Error processing sale ID {sale.id}: {e_inner}")
                continue

        print(f"DEBUG: Transformation done. Record count: {len(sales_data)}")
        date_range_str = f"{start_date or 'Inicio'} - {end_date or 'Hoy'}"

        # 3. Generate File
        if format == "pdf":
            buffer = report_service.generate_sales_pdf(sales_data, date_range_str)
            media_type = "application/pdf"
            filename = f"Reporte_Ventas_ViveresApp_{date.today()}.pdf"
            content_disposition = f"inline; filename={filename}"
        else:
            buffer = report_service.generate_sales_excel(sales_data)
            media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            filename = f"Reporte_Ventas_ViveresApp_{date.today()}.xlsx"
            content_disposition = f"attachment; filename={filename}"
        
        print("DEBUG: Report generation success. Sending response.")
        return Response(
            content=buffer.getvalue(),
            media_type=media_type,
            headers={"Content-Disposition": content_disposition}
        )
    except Exception as e:
        import traceback
        traceback.print_exc()
        return Response(content=f"Error fatal: {str(e)}", status_code=500)



# ==========================================
# ESTADOS FINANCIEROS (PDF Y EXCEL)
# ==========================================

@router.get("/financial/income-statement/export")
async def export_income_statement(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    format: str = Query("pdf", enum=["pdf", "excel"]),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el Estado de Resultados (Ganancias y Pérdidas) en PDF o Excel."""
    from app.services.financial_report_service import FinancialReportService

    if format == "excel":
        content = await FinancialReportService.generate_income_statement_excel(db, start_date, end_date)
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=Estado_Resultados_{date.today()}.xlsx"},
        )
    content = await FinancialReportService.generate_income_statement_pdf(db, start_date, end_date)
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename=Estado_Resultados_{date.today()}.pdf"},
    )


@router.get("/financial/balance-sheet/export")
async def export_balance_sheet(
    end_date: Optional[date] = None,
    format: str = Query("pdf", enum=["pdf", "excel"]),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el Balance General Simplificado en PDF o Excel."""
    from app.services.financial_report_service import FinancialReportService

    if format == "excel":
        content = await FinancialReportService.generate_balance_sheet_excel(db, end_date)
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=Balance_General_{date.today()}.xlsx"},
        )
    content = await FinancialReportService.generate_balance_sheet_pdf(db, end_date)
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename=Balance_General_{date.today()}.pdf"},
    )


@router.get("/financial/cash-flow/export")
async def export_cash_flow(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    format: str = Query("pdf", enum=["pdf", "excel"]),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el Estado de Flujo de Efectivo en PDF o Excel."""
    from app.services.financial_report_service import FinancialReportService

    if format == "excel":
        content = await FinancialReportService.generate_cash_flow_excel(db, start_date, end_date)
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=Flujo_Efectivo_{date.today()}.xlsx"},
        )
    content = await FinancialReportService.generate_cash_flow_pdf(db, start_date, end_date)
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename=Flujo_Efectivo_{date.today()}.pdf"},
    )



# ==========================================
# MANUALES EN PDF (INSTALACIÓN Y USUARIO)
# ==========================================

@router.get("/manuals/installation")
async def download_installation_manual(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_active_user),
):
    """Genera y descarga el Manual Técnico de Instalación en PDF."""
    from app.services.manual_pdf_service import ManualPdfService

    cfg = await SettingController.get_resolved_config(db)
    content = ManualPdfService.generate_installation_manual_pdf(
        cfg.business_info.name, cfg.business_info.rif
    )
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=Manual_Tecnico_Instalacion.pdf"},
    )


@router.get("/manuals/user")
async def download_user_manual(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_active_user),
):
    """Genera y descarga el Manual de Usuario Final en PDF."""
    from app.services.manual_pdf_service import ManualPdfService

    cfg = await SettingController.get_resolved_config(db)
    content = ManualPdfService.generate_user_manual_pdf(
        cfg.business_info.name, cfg.business_info.rif
    )
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=Manual_Usuario_Final.pdf"},
    )



@router.get("/credits/export")
async def export_credits_report(
    format: str = Query("pdf", pattern="^(pdf|excel)$"),
    status_filter: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el reporte de Cuentas por Cobrar (Fiados) en PDF o Excel."""
    from app.services.operational_report_service import OperationalReportService

    content = await OperationalReportService.generate_credits_report(
        db, fmt=format, status_filter=status_filter
    )
    ext = "pdf" if format == "pdf" else "xlsx"
    media = (
        "application/pdf"
        if format == "pdf"
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    return Response(
        content=content,
        media_type=media,
        headers={"Content-Disposition": f"attachment; filename=Reporte_Fiados.{ext}"},
    )


@router.get("/expenses/export")
async def export_expenses_report(
    format: str = Query("pdf", pattern="^(pdf|excel)$"),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    category: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el reporte de Gastos Operativos en PDF o Excel."""
    from app.services.operational_report_service import OperationalReportService

    content = await OperationalReportService.generate_expenses_report(
        db, fmt=format, start_date=start_date, end_date=end_date, category=category
    )
    ext = "pdf" if format == "pdf" else "xlsx"
    media = (
        "application/pdf"
        if format == "pdf"
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    return Response(
        content=content,
        media_type=media,
        headers={"Content-Disposition": f"attachment; filename=Reporte_Gastos.{ext}"},
    )


@router.get("/cash-sessions/export")
async def export_cash_sessions_report(
    format: str = Query("pdf", pattern="^(pdf|excel)$"),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el reporte de Arqueos de Caja por Turno en PDF o Excel."""
    from app.services.operational_report_service import OperationalReportService

    content = await OperationalReportService.generate_cash_sessions_report(
        db, fmt=format, start_date=start_date, end_date=end_date
    )
    ext = "pdf" if format == "pdf" else "xlsx"
    media = (
        "application/pdf"
        if format == "pdf"
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    return Response(
        content=content,
        media_type=media,
        headers={"Content-Disposition": f"attachment; filename=Reporte_Arqueos_Caja.{ext}"},
    )


@router.get("/returns/export")
async def export_returns_report(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    format: str = Query("pdf", enum=["pdf", "excel"]),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """
    Export a combined report of returns and exchanges with financial impact summary.
    """
    from app.models.sale_return import SaleReturn, SaleReturnItem
    from app.models.sale_exchange import SaleExchange, SaleExchangeItemOut, SaleExchangeItemIn

    try:
        # 1. Query Returns
        returns_query = (
            select(SaleReturn)
            .options(
                selectinload(SaleReturn.items).selectinload(SaleReturnItem.product),
                selectinload(SaleReturn.sale)
            )
            .order_by(SaleReturn.created_at.desc())
        )
        if start_date:
            returns_query = returns_query.where(func.date(SaleReturn.created_at) >= start_date)
        if end_date:
            returns_query = returns_query.where(func.date(SaleReturn.created_at) <= end_date)

        result_returns = await db.execute(returns_query)
        returns = result_returns.scalars().all()

        # 2. Query Exchanges
        exchanges_query = (
            select(SaleExchange)
            .options(
                selectinload(SaleExchange.items_out).selectinload(SaleExchangeItemOut.product),
                selectinload(SaleExchange.items_in).selectinload(SaleExchangeItemIn.product),
                selectinload(SaleExchange.sale)
            )
            .order_by(SaleExchange.created_at.desc())
        )
        if start_date:
            exchanges_query = exchanges_query.where(func.date(SaleExchange.created_at) >= start_date)
        if end_date:
            exchanges_query = exchanges_query.where(func.date(SaleExchange.created_at) <= end_date)

        result_exchanges = await db.execute(exchanges_query)
        exchanges = result_exchanges.scalars().all()

        # 3. Transform data into unified list
        combined_data = []
        for r in returns:
            items_str = ", ".join([f"{item.product_name} (x{item.quantity})" for item in r.items]) if r.items else "N/A"
            combined_data.append({
                "id": r.id,
                "type": "Devolución",
                "sale_id": r.sale_id,
                "date": r.created_at.strftime("%Y-%m-%d %H:%M") if r.created_at else "N/A",
                "items": items_str,
                "amount": r.total_refund_usd or 0.0,
                "reason": (r.reason or "-")[:40],
                "status": "Completada"
            })

        for ex in exchanges:
            items_out_str = ", ".join([f"{item.product_name} (x{item.quantity})" for item in ex.items_out]) if ex.items_out else "N/A"
            items_in_str = ", ".join([f"{item.product_name} (x{item.quantity})" for item in ex.items_in]) if ex.items_in else "N/A"
            combined_data.append({
                "id": ex.id,
                "type": "Cambio",
                "sale_id": ex.sale_id,
                "date": ex.created_at.strftime("%Y-%m-%d %H:%M") if ex.created_at else "N/A",
                "items": f"Sale: {items_out_str} | Entra: {items_in_str}",
                "amount": ex.total_difference_usd or 0.0,
                "reason": (ex.reason or "-")[:40],
                "status": "Completado"
            })

        # Sort combined data by date descending
        combined_data.sort(key=lambda x: x["date"], reverse=True)

        if format == "excel":
            buffer = report_service.generate_returns_excel(combined_data)
            filename = f"Reporte_Devoluciones_Cambios_{date.today()}.xlsx"
            return Response(
                content=buffer.getvalue(),
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": f"attachment; filename={filename}"}
            )

        buffer = report_service.generate_returns_pdf(combined_data)
        filename = f"Reporte_Devoluciones_Cambios_{date.today()}.pdf"
        return Response(
            content=buffer.getvalue(),
            media_type="application/pdf",
            headers={"Content-Disposition": f"inline; filename={filename}"}
        )
    except Exception as e:
        import traceback
        traceback.print_exc()
        return Response(content=f"Error fatal: {str(e)}", status_code=500)



# ==========================================
# ESTADOS FINANCIEROS (PDF Y EXCEL)
# ==========================================

@router.get("/financial/income-statement/export")
async def export_income_statement(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    format: str = Query("pdf", enum=["pdf", "excel"]),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el Estado de Resultados (Ganancias y Pérdidas) en PDF o Excel."""
    from app.services.financial_report_service import FinancialReportService

    if format == "excel":
        content = await FinancialReportService.generate_income_statement_excel(db, start_date, end_date)
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=Estado_Resultados_{date.today()}.xlsx"},
        )
    content = await FinancialReportService.generate_income_statement_pdf(db, start_date, end_date)
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename=Estado_Resultados_{date.today()}.pdf"},
    )


@router.get("/financial/balance-sheet/export")
async def export_balance_sheet(
    end_date: Optional[date] = None,
    format: str = Query("pdf", enum=["pdf", "excel"]),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el Balance General Simplificado en PDF o Excel."""
    from app.services.financial_report_service import FinancialReportService

    if format == "excel":
        content = await FinancialReportService.generate_balance_sheet_excel(db, end_date)
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=Balance_General_{date.today()}.xlsx"},
        )
    content = await FinancialReportService.generate_balance_sheet_pdf(db, end_date)
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename=Balance_General_{date.today()}.pdf"},
    )


@router.get("/financial/cash-flow/export")
async def export_cash_flow(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    format: str = Query("pdf", enum=["pdf", "excel"]),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el Estado de Flujo de Efectivo en PDF o Excel."""
    from app.services.financial_report_service import FinancialReportService

    if format == "excel":
        content = await FinancialReportService.generate_cash_flow_excel(db, start_date, end_date)
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=Flujo_Efectivo_{date.today()}.xlsx"},
        )
    content = await FinancialReportService.generate_cash_flow_pdf(db, start_date, end_date)
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename=Flujo_Efectivo_{date.today()}.pdf"},
    )



# ==========================================
# MANUALES EN PDF (INSTALACIÓN Y USUARIO)
# ==========================================

@router.get("/manuals/installation")
async def download_installation_manual(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_active_user),
):
    """Genera y descarga el Manual Técnico de Instalación en PDF."""
    from app.services.manual_pdf_service import ManualPdfService

    cfg = await SettingController.get_resolved_config(db)
    content = ManualPdfService.generate_installation_manual_pdf(
        cfg.business_info.name, cfg.business_info.rif
    )
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=Manual_Tecnico_Instalacion.pdf"},
    )


@router.get("/manuals/user")
async def download_user_manual(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_active_user),
):
    """Genera y descarga el Manual de Usuario Final en PDF."""
    from app.services.manual_pdf_service import ManualPdfService

    cfg = await SettingController.get_resolved_config(db)
    content = ManualPdfService.generate_user_manual_pdf(
        cfg.business_info.name, cfg.business_info.rif
    )
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=Manual_Usuario_Final.pdf"},
    )



@router.get("/credits/export")
async def export_credits_report(
    format: str = Query("pdf", pattern="^(pdf|excel)$"),
    status_filter: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el reporte de Cuentas por Cobrar (Fiados) en PDF o Excel."""
    from app.services.operational_report_service import OperationalReportService

    content = await OperationalReportService.generate_credits_report(
        db, fmt=format, status_filter=status_filter
    )
    ext = "pdf" if format == "pdf" else "xlsx"
    media = (
        "application/pdf"
        if format == "pdf"
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    return Response(
        content=content,
        media_type=media,
        headers={"Content-Disposition": f"attachment; filename=Reporte_Fiados.{ext}"},
    )


@router.get("/expenses/export")
async def export_expenses_report(
    format: str = Query("pdf", pattern="^(pdf|excel)$"),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    category: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el reporte de Gastos Operativos en PDF o Excel."""
    from app.services.operational_report_service import OperationalReportService

    content = await OperationalReportService.generate_expenses_report(
        db, fmt=format, start_date=start_date, end_date=end_date, category=category
    )
    ext = "pdf" if format == "pdf" else "xlsx"
    media = (
        "application/pdf"
        if format == "pdf"
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    return Response(
        content=content,
        media_type=media,
        headers={"Content-Disposition": f"attachment; filename=Reporte_Gastos.{ext}"},
    )


@router.get("/cash-sessions/export")
async def export_cash_sessions_report(
    format: str = Query("pdf", pattern="^(pdf|excel)$"),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el reporte de Arqueos de Caja por Turno en PDF o Excel."""
    from app.services.operational_report_service import OperationalReportService

    content = await OperationalReportService.generate_cash_sessions_report(
        db, fmt=format, start_date=start_date, end_date=end_date
    )
    ext = "pdf" if format == "pdf" else "xlsx"
    media = (
        "application/pdf"
        if format == "pdf"
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    return Response(
        content=content,
        media_type=media,
        headers={"Content-Disposition": f"attachment; filename=Reporte_Arqueos_Caja.{ext}"},
    )

@router.get("/inventory/export")
async def export_inventory_report(
    filter: str = Query("all", enum=["all", "low_stock", "zero_stock"]),
    provider_id: Optional[int] = Query(None, description="Filtrar inventario por proveedor"),
    format: str = Query("pdf", enum=["pdf", "excel"]),
    type: str = Query("standard", enum=["standard", "code_name", "prices"]),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN, UserRole.INVENTORY_MANAGER])),
):
    """
    Export inventory report.
    """
    from app.models.product import Product

    query = select(Product).options(joinedload(Product.provider), joinedload(Product.category))
    if filter == "low_stock":
        query = query.where(Product.stock_quantity <= Product.min_stock_level)
    elif filter == "zero_stock":         
        query = query.where(Product.stock_quantity == 0)

    if provider_id is not None:
        query = query.where(Product.provider_id == provider_id)
    
    result = await db.execute(query)
    products = result.scalars().all()

    provider_name = None
    if provider_id is not None:
        provider_name = next(
            (prod.provider.name for prod in products if prod.provider and prod.provider.id == provider_id),
            None,
        )

    products_data = []
    for prod in products:
        margin_val = prod.profit_margin if prod.profit_margin is not None else 0.30
        tax_val = prod.tax_rate if prod.tax_rate is not None else 0.16
        margin_pct = f"{round(margin_val * 100, 2):g}%"
        tax_pct = f"{round(tax_val * 100, 2):g}%"
        products_data.append({
            "id": prod.id,
            "barcode": prod.barcode or "N/A",
            "name": prod.name,
            "description": prod.description or "",
            "category": prod.category.name if prod.category else "Sin Categoría",
            "provider": prod.provider.name if prod.provider else "Sin Proveedor",
            "stock": prod.stock_quantity or 0,
            "min_stock": prod.min_stock_level or 0,
            "cost": prod.cost_price or 0.0,
            "price": prod.price_usd or 0.0,
            "offer_price": prod.offer_price_usd or 0.0,
            "margin": margin_pct,
            "tax_rate": tax_pct,
            "is_public": "Sí" if prod.is_public else "No",
            "apply_iva_web": "Sí" if prod.apply_iva_web else "No",
        })
    
    if format == "pdf":
        buffer = report_service.generate_inventory_pdf(products_data, report_type=type, provider_name=provider_name)
        media_type = "application/pdf"
        filename = f"Reporte_Inventario_ViveresApp_{date.today()}.pdf"
        content_disposition = f"inline; filename={filename}"
    else:
        buffer = report_service.generate_inventory_excel(products_data, report_type=type, provider_name=provider_name)
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        filename = f"Reporte_Inventario_ViveresApp_{date.today()}.xlsx"
        content_disposition = f"attachment; filename={filename}"

    return Response(
        content=buffer.getvalue(),
        media_type=media_type,
        headers={"Content-Disposition": content_disposition}
    )


from pydantic import BaseModel
class LabelRequest(BaseModel):
    product_id: int
    name: str
    price: float
    quantity: int = 1

@router.post("/labels/generate")
async def generate_labels(
    items: list[LabelRequest],
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN, UserRole.INVENTORY_MANAGER])),
):
    """
    Generate PDF labels for the provided items.
    """
    # Flatten logic: if item.quantity > 1, add it multiple times
    flattened_items = []
    for item in items:
        for _ in range(item.quantity):
            flattened_items.append({
                "name": item.name,
                "price": item.price
            })
            
    buffer = report_service.generate_labels_pdf(flattened_items)
    
    return Response(
        content=buffer.getvalue(),
        media_type="application/pdf",
        headers={"Content-Disposition": "inline; filename=Etiquetas_ViveresApp.pdf"}
    )




@router.get("/qr-pdf")
async def generate_store_qr(
    url: str = "http://localhost:3000/catalog",
    name: Optional[str] = None,
    phone: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    import os
    from PIL import Image

    cfg = await SettingController.get_resolved_config(db)
    biz = cfg.business_info
    biz_name = (name if name and name != settings.BUSINESS_NAME else None) or biz.name or settings.BUSINESS_NAME
    biz_phone = phone or biz.phone or settings.BUSINESS_PHONE
    biz_desc = biz.description or "Catálogo digital y pedidos en línea"
    biz_ig = (biz.instagram or "").strip()
    biz_addr = (biz.address or "").strip()

    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=letter)
    width, height = letter

    # Fondo suave
    c.setFillColor(colors.HexColor("#F8FAFC"))
    c.rect(0, 0, width, height, fill=True, stroke=False)

    # Cabecera oscura corporativa
    header_h = 155
    c.setFillColor(colors.HexColor("#0F172A"))
    c.rect(0, height - header_h, width, header_h, fill=True, stroke=False)
    c.setFillColor(colors.HexColor("#4F46E5"))
    c.rect(0, height - header_h - 4, width, 4, fill=True, stroke=False)

    # Logo de la tienda al lado izquierdo del título (si existe en static/uploads/...)
    title_str = biz_name.upper()[:34]
    title_font_size = 24
    title_w = c.stringWidth(title_str, "Helvetica-Bold", title_font_size)
    box = 54
    gap = 14
    logo_drawn = False
    logo_url = (biz.logo_url or "").strip()
    if logo_url:
        local_rel = logo_url.lstrip("/")
        candidates = [
            local_rel,
            os.path.join("app", local_rel),
            os.path.join(os.getcwd(), local_rel),
        ]
        for cand in candidates:
            if os.path.isfile(cand):
                try:
                    pil_img = Image.open(cand).convert("RGBA")
                    logo_buf = io.BytesIO()
                    pil_img.save(logo_buf, format="PNG")
                    logo_buf.seek(0)
                    total_w = box + gap + title_w
                    lx = max(36, (width - total_w) / 2)
                    ly = height - 88
                    c.setFillColor(colors.white)
                    c.roundRect(lx - 4, ly - 4, box + 8, box + 8, 12, fill=True, stroke=False)
                    c.drawImage(ImageReader(logo_buf), lx, ly, width=box, height=box, mask="auto")

                    c.setFillColor(colors.white)
                    c.setFont("Helvetica-Bold", title_font_size)
                    c.drawString(lx + box + gap, ly + (box / 2) - 8, title_str)
                    logo_drawn = True
                    break
                except Exception:
                    pass

    if logo_drawn:
        c.setFillColor(colors.HexColor("#CBD5E1"))
        c.setFont("Helvetica", 10.5)
        c.drawCentredString(width / 2, height - 122, biz_desc[:70])
    else:
        c.setFillColor(colors.white)
        c.setFont("Helvetica-Bold", 26)
        c.drawCentredString(width / 2, height - 74, title_str)
        c.setFillColor(colors.HexColor("#CBD5E1"))
        c.setFont("Helvetica", 11.5)
        c.drawCentredString(width / 2, height - 104, biz_desc[:70])

    # Tarjeta central blanca para el QR
    card_w = 410
    card_h = 445
    card_x = (width - card_w) / 2
    card_y = height - header_h - 45 - card_h

    c.setFillColor(colors.white)
    c.setStrokeColor(colors.HexColor("#E2E8F0"))
    c.setLineWidth(1.5)
    c.roundRect(card_x, card_y, card_w, card_h, 20, fill=True, stroke=True)

    c.setFillColor(colors.HexColor("#1E1B4B"))
    c.setFont("Helvetica-Bold", 22)
    c.drawCentredString(width / 2, card_y + card_h - 44, "¡ESCANEA PARA COMPRAR!")

    c.setFillColor(colors.HexColor("#64748B"))
    c.setFont("Helvetica", 11)
    c.drawCentredString(width / 2, card_y + card_h - 66, "Consulta precios, stock disponible y arma tu pedido en línea")

    # QR con borde suave
    qr = qrcode.QRCode(box_size=10, border=2)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#0F172A", back_color="white")
    img_buffer = io.BytesIO()
    img.save(img_buffer)
    img_buffer.seek(0)

    qr_size = 275
    x_qr = (width - qr_size) / 2
    y_qr = card_y + 82
    c.setStrokeColor(colors.HexColor("#C7D2FE"))
    c.setLineWidth(1.2)
    c.roundRect(x_qr - 10, y_qr - 10, qr_size + 20, qr_size + 20, 14, fill=False, stroke=True)
    c.drawImage(ImageReader(img_buffer), x_qr, y_qr, width=qr_size, height=qr_size)

    c.setFillColor(colors.HexColor("#4F46E5"))
    c.setFont("Helvetica-Bold", 12)
    c.drawCentredString(width / 2, card_y + 34, "Apunta con la cámara de tu teléfono")

    # Pie de contacto de la tienda
    footer_y = card_y - 32
    c.setFillColor(colors.HexColor("#0F172A"))
    c.setFont("Helvetica-Bold", 12)
    contact_parts = []
    if biz_phone:
        contact_parts.append(f"WhatsApp: {biz_phone}")
    if biz_ig:
        contact_parts.append(f"Instagram: {biz_ig}")
    if contact_parts:
        c.drawCentredString(width / 2, footer_y, "   |   ".join(contact_parts))
    if biz_addr:
        c.setFillColor(colors.HexColor("#475569"))
        c.setFont("Helvetica", 9.5)
        c.drawCentredString(width / 2, footer_y - 20, biz_addr[:85])

    c.showPage()
    c.save()

    buffer.seek(0)
    return Response(
        content=buffer.getvalue(),
        media_type="application/pdf",
        headers={"Content-Disposition": "inline; filename=ficha_qr.pdf"},
    )


@router.get("/payment-qr/pago-movil")
async def generate_pago_movil_qr(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    cfg = await SettingController.get_resolved_config(db)
    pm = cfg.payment_methods.pago_movil
    biz = cfg.business_info
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=letter)
    width, height = letter

    # Format data for QR — texto plano estándar legible por apps bancarias
    bank_code = pm.banco or "0102"
    bank_names_map = {
        "0102": "Banco de Venezuela",
        "0108": "Provincial",
        "0105": "Mercantil",
        "0134": "Banesco",
        "0191": "BNC",
        "0172": "Bancamiga",
        "0114": "Bancaribe",
        "0115": "Exterior",
        "0128": "Caroní",
        "0151": "Fondo Común",
        "0163": "Del Tesoro",
        "0166": "Agrícola",
        "0168": "Bancrecer",
        "0171": "Activo",
        "0174": "Banplus",
        "0175": "Bicentenario",
        "0177": "Banfanb",
        "0196": "Mi Banco",
    }
    bank_name_str = bank_names_map.get(bank_code, bank_code)
    qr_data = (
        f"Pago Movil\n"
        f"Banco: {bank_name_str} ({bank_code})\n"
        f"Telefono: {pm.telefono}\n"
        f"Cedula/RIF: {pm.rif_ci}\n"
        f"Titular: {pm.nombre}"
    )

    qr = qrcode.QRCode(box_size=10, border=2, error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(qr_data)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")

    img_buffer = io.BytesIO()
    img.save(img_buffer)
    img_buffer.seek(0)

    # 1. Background clean white
    c.setFillColor(colors.HexColor("#FFFFFF"))
    c.rect(0, 0, width, height, fill=True, stroke=False)

    # 2. Header Bar with Deep Indigo
    c.setFillColor(colors.HexColor("#312E81"))
    c.rect(0, height - 125, width, 125, fill=True, stroke=False)

    c.setFillColor(colors.HexColor("#4F46E5"))
    c.rect(0, height - 128, width, 3, fill=True, stroke=False)

    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 24)
    c.drawCentredString(width / 2, height - 52, "FICHA OFICIAL DE PAGO MÓVIL")

    c.setFont("Helvetica-Bold", 14)
    c.drawCentredString(width / 2, height - 80, (biz.name or "VIVERES APP").upper())

    c.setFont("Helvetica", 10)
    rif_text = f"RIF: {biz.rif}" if biz.rif else ""
    phone_text = f" • Telf: {biz.phone}" if biz.phone else ""
    c.drawCentredString(width / 2, height - 100, f"{rif_text}{phone_text}")

    # 3. QR Card Container
    qr_card_w = 320
    qr_card_h = 320
    x_qr_card = (width - qr_card_w) / 2
    y_qr_card = height - 150 - qr_card_h

    c.setFillColor(colors.HexColor("#F8FAFC"))
    c.setStrokeColor(colors.HexColor("#E2E8F0"))
    c.setLineWidth(1.5)
    c.roundRect(x_qr_card, y_qr_card, qr_card_w, qr_card_h, 16, fill=True, stroke=True)

    # Top mini-badge in QR card
    c.setFillColor(colors.HexColor("#EEF2FF"))
    c.setStrokeColor(colors.HexColor("#C7D2FE"))
    c.roundRect(x_qr_card + 35, y_qr_card + qr_card_h - 28, qr_card_w - 70, 20, 10, fill=True, stroke=True)
    c.setFillColor(colors.HexColor("#4338CA"))
    c.setFont("Helvetica-Bold", 9)
    c.drawCentredString(width / 2, y_qr_card + qr_card_h - 22, "ESCANEA CON TU BANCA MÓVIL")

    # QR Image
    qr_size = 250
    x_qr = (width - qr_size) / 2
    y_qr = y_qr_card + 20
    c.drawImage(ImageReader(img_buffer), x_qr, y_qr, width=qr_size, height=qr_size)

    # 4. Details Panel Background
    details_w = width - 120
    details_h = 160
    x_details = 60
    y_details = y_qr_card - details_h - 20

    c.setFillColor(colors.HexColor("#F1F5F9"))
    c.setStrokeColor(colors.HexColor("#CBD5E1"))
    c.setLineWidth(1)
    c.roundRect(x_details, y_details, details_w, details_h, 14, fill=True, stroke=True)

    # Header inside details box
    c.setFillColor(colors.HexColor("#1E293B"))
    c.setFont("Helvetica-Bold", 13)
    c.drawString(x_details + 25, y_details + details_h - 26, "DATOS PARA TRANSFERENCIA MANUAL")

    # Decorative separator line
    c.setStrokeColor(colors.HexColor("#E2E8F0"))
    c.line(x_details + 25, y_details + details_h - 34, x_details + details_w - 25, y_details + details_h - 34)

    bank_display = f"{bank_name_str} ({bank_code})"

    items = [
        ("BANCO DESTINO:", bank_display),
        ("TELÉFONO:", pm.telefono or "No configurado"),
        ("CÉDULA / RIF:", pm.rif_ci or "No configurado"),
        ("TITULAR:", pm.nombre or (biz.name or "Comercio")),
    ]

    y_row = y_details + details_h - 60
    for label, val in items:
        c.setFont("Helvetica-Bold", 10.5)
        c.setFillColor(colors.HexColor("#4F46E5"))
        c.drawString(x_details + 30, y_row, label)

        c.setFont("Helvetica-Bold", 11)
        c.setFillColor(colors.HexColor("#0F172A"))
        c.drawString(x_details + 180, y_row, val)
        y_row -= 25

    # 5. Footer info
    c.setFillColor(colors.HexColor("#64748B"))
    c.setFont("Helvetica-Bold", 10)
    c.drawCentredString(width / 2, 45, "¡Gracias por su compra! Por favor envíe el capture de su comprobante al WhatsApp.")
    c.setFont("Helvetica", 8.5)
    c.setFillColor(colors.HexColor("#94A3B8"))
    c.drawCentredString(width / 2, 30, f"{biz.name} • Sistema de Gestión y Ventas")

    c.showPage()
    c.save()

    buffer.seek(0)
    return Response(
        content=buffer.getvalue(),
        media_type="application/pdf",
        headers={"Content-Disposition": "inline; filename=pago_movil_qr.pdf"},
    )


@router.get("/payment-qr/digital")
async def generate_digital_qr(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    cfg = await SettingController.get_resolved_config(db)
    pm = cfg.payment_methods
    biz = cfg.business_info

    paypal_email = (pm.paypal.correo or "").strip()
    binance_id = (pm.binance.pay_id or pm.binance.info or "").strip()
    zinli_email = (pm.zinli.correo or pm.zinli.info or "").strip()
    airtm_email = (pm.airtm.correo or "").strip()

    # Construir lista de métodos digitales activos dinámicamente
    active_methods = []

    if binance_id:
        active_methods.append({
            "name": "Binance Pay",
            "type": "binance",
            "header_bg": "#D97706",
            "badge_bg": "#FEF3C7",
            "badge_text": "#92400E",
            "badge": "USDT / Crypto",
            "qr_data": binance_id,
            "label": "Pay ID / Cuenta:",
            "val": binance_id,
            "note": pm.binance.extra or "Pagos instantáneos sin comisión vía Binance Pay",
        })

    if zinli_email:
        active_methods.append({
            "name": "Zinli",
            "type": "zinli",
            "header_bg": "#6B31F7",
            "badge_bg": "#EDE9FE",
            "badge_text": "#5B21B6",
            "badge": "USD Billetera",
            "qr_data": f"mailto:{zinli_email}",
            "label": "Correo Zinli:",
            "val": zinli_email,
            "note": pm.zinli.extra or "Transferencia directa entre billeteras Zinli",
        })

    if paypal_email:
        paypal_link = f"https://www.paypal.com/paypalme/{paypal_email.split('@')[0]}" if "@" in paypal_email else paypal_email
        active_methods.append({
            "name": "PayPal",
            "type": "paypal",
            "header_bg": "#003087",
            "badge_bg": "#DBEAFE",
            "badge_text": "#1E40AF",
            "badge": "USD Internacional",
            "qr_data": paypal_link if paypal_link.startswith("http") else f"mailto:{paypal_email}",
            "label": "Correo PayPal:",
            "val": paypal_email,
            "note": "Enviar como pago a amigos o familiares sin comisión",
        })

    if airtm_email:
        active_methods.append({
            "name": "Airtm",
            "type": "airtm",
            "header_bg": "#007A87",
            "badge_bg": "#CCFBF1",
            "badge_text": "#115E59",
            "badge": "AirUSD",
            "qr_data": f"mailto:{airtm_email}",
            "label": "Correo Airtm:",
            "val": airtm_email,
            "note": "Envío directo a cuenta Airtm del comercio",
        })

    # Si ninguno está configurado aún en BD, incluir muestras guiadas
    if not active_methods:
        active_methods = [
            {
                "name": "Binance Pay",
                "type": "binance",
                "header_bg": "#D97706",
                "badge_bg": "#FEF3C7",
                "badge_text": "#92400E",
                "badge": "USDT",
                "qr_data": "Binance Pay ID no configurado",
                "label": "Pay ID:",
                "val": "Configure su Pay ID en Configuración",
                "note": "Acepta criptoactivos en dólares USDT",
            },
            {
                "name": "Zinli",
                "type": "zinli",
                "header_bg": "#6B31F7",
                "badge_bg": "#EDE9FE",
                "badge_text": "#5B21B6",
                "badge": "USD",
                "qr_data": "Zinli no configurado",
                "label": "Correo Zinli:",
                "val": "Configure su correo en Configuración",
                "note": "Acepta pagos con tarjeta virtual Zinli",
            }
        ]

    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=letter)
    width, height = letter

    # Fondo blanco limpio
    c.setFillColor(colors.HexColor("#FFFFFF"))
    c.rect(0, 0, width, height, fill=True, stroke=False)

    # Barra superior
    c.setFillColor(colors.HexColor("#0F172A"))
    c.rect(0, height - 110, width, 110, fill=True, stroke=False)

    c.setFillColor(colors.HexColor("#38BDF8"))
    c.rect(0, height - 113, width, 3, fill=True, stroke=False)

    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 22)
    c.drawCentredString(width / 2, height - 48, "MÉTODOS DE PAGO INTERNACIONAL")

    c.setFont("Helvetica-Bold", 13)
    c.drawCentredString(width / 2, height - 72, (biz.name or "VIVERES APP").upper())

    c.setFont("Helvetica", 9.5)
    c.setFillColor(colors.HexColor("#94A3B8"))
    c.drawCentredString(width / 2, height - 90, "Criptomonedas y Billeteras Digitales en Dólares (USD / USDT)")

    # Renderizado Dinámico de Métodos Activos
    num_m = len(active_methods)
    card_margin_x = 35
    usable_w = width - (card_margin_x * 2)

    if num_m == 1:
        card_w = min(usable_w, 380)
        card_h = 360
        x_start = (width - card_w) / 2
        y_start = height - 140 - card_h
        slots = [(x_start, y_start, card_w, card_h)]
        qr_dim = 180
    elif num_m == 2:
        gap = 20
        card_w = (usable_w - gap) / 2
        card_h = 370
        slots = [
            (card_margin_x, height - 140 - card_h, card_w, card_h),
            (card_margin_x + card_w + gap, height - 140 - card_h, card_w, card_h)
        ]
        qr_dim = 160
    else:
        gap_x = 18
        gap_y = 16
        card_w = (usable_w - gap_x) / 2
        card_h = 240
        y_top = height - 130 - card_h
        y_bottom = y_top - card_h - gap_y
        slots = [
            (card_margin_x, y_top, card_w, card_h),
            (card_margin_x + card_w + gap_x, y_top, card_w, card_h),
            (card_margin_x, y_bottom, card_w, card_h),
            (card_margin_x + card_w + gap_x, y_bottom, card_w, card_h),
        ]
        qr_dim = 115

    for idx, m in enumerate(active_methods[:4]):
        cx, cy, cw, ch = slots[idx]

        # Card container
        c.setFillColor(colors.HexColor("#F8FAFC"))
        c.setStrokeColor(colors.HexColor("#E2E8F0"))
        c.setLineWidth(1)
        c.roundRect(cx, cy, cw, ch, 12, fill=True, stroke=True)

        # Header card strip
        c.setFillColor(colors.HexColor(m["header_bg"]))
        c.roundRect(cx, cy + ch - 34, cw, 34, 12, fill=True, stroke=False)
        c.rect(cx, cy + ch - 34, cw, 12, fill=True, stroke=False)

        # Title
        c.setFillColor(colors.white)
        c.setFont("Helvetica-Bold", 13)
        c.drawString(cx + 14, cy + ch - 22, m["name"])

        # Badge
        badge_w = 80
        c.setFillColor(colors.HexColor(m["badge_bg"]))
        c.roundRect(cx + cw - badge_w - 10, cy + ch - 26, badge_w, 18, 9, fill=True, stroke=False)
        c.setFillColor(colors.HexColor(m["badge_text"]))
        c.setFont("Helvetica-Bold", 7.5)
        c.drawCentredString(cx + cw - (badge_w / 2) - 10, cy + ch - 18, m["badge"])

        # Generate QR
        qr_obj = qrcode.QRCode(box_size=5, border=2, error_correction=qrcode.constants.ERROR_CORRECT_M)
        qr_obj.add_data(m["qr_data"])
        qr_obj.make(fit=True)
        img_obj = qr_obj.make_image(fill_color="black", back_color="white")
        qr_buf = io.BytesIO()
        img_obj.save(qr_buf)
        qr_buf.seek(0)

        # Draw QR
        x_qr = cx + (cw - qr_dim) / 2
        y_qr = cy + ch - 34 - qr_dim - 10
        c.drawImage(ImageReader(qr_buf), x_qr, y_qr, width=qr_dim, height=qr_dim)

        # Label and Value
        c.setFillColor(colors.HexColor("#64748B"))
        c.setFont("Helvetica-Bold", 8.5)
        c.drawCentredString(cx + (cw / 2), y_qr - 14, m["label"])

        c.setFillColor(colors.HexColor("#0F172A"))
        c.setFont("Helvetica-Bold", 10.5)
        val_str = m["val"]
        if len(val_str) > 28:
            val_str = val_str[:26] + "..."
        c.drawCentredString(cx + (cw / 2), y_qr - 28, val_str)

        # Note
        c.setFillColor(colors.HexColor("#94A3B8"))
        c.setFont("Helvetica-Oblique", 7.5)
        c.drawCentredString(cx + (cw / 2), y_qr - 40, m["note"][:45])

    # Bottom Instructions Box
    inst_h = 60
    inst_y = 35
    c.setFillColor(colors.HexColor("#F1F5F9"))
    c.setStrokeColor(colors.HexColor("#CBD5E1"))
    c.roundRect(card_margin_x, inst_y, usable_w, inst_h, 10, fill=True, stroke=True)

    c.setFillColor(colors.HexColor("#1E293B"))
    c.setFont("Helvetica-Bold", 9.5)
    c.drawCentredString(width / 2, inst_y + 42, "INSTRUCCIONES PARA PAGOS DIGITALES")

    c.setFont("Helvetica", 8)
    c.setFillColor(colors.HexColor("#475569"))
    c.drawCentredString(width / 2, inst_y + 26, "1. Abre tu aplicación (Binance, Zinli, PayPal o Airtm) y escanea el código correspondiente.")
    c.drawCentredString(width / 2, inst_y + 13, "2. Realiza el pago por el monto acordado en dólares y envía el capture al WhatsApp del comercio.")

    c.showPage()
    c.save()

    buffer.seek(0)
    return Response(
        content=buffer.getvalue(),
        media_type="application/pdf",
        headers={"Content-Disposition": "inline; filename=pagos_digitales_qr.pdf"},
    )


@router.get("/dashboard/stats")
async def get_dashboard_stats(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """
    Get summary stats for the dashboard.
    """
    from datetime import datetime, time

    today = datetime.now().date()
    start_of_day = datetime.combine(today, time.min)
    end_of_day = datetime.combine(today, time.max)

    # 1. Total Sales Today (Count & Amount)
    query_sales = select(func.count(Sale.id), func.sum(Sale.total_amount_usd)).where(
        Sale.created_at >= start_of_day,
        Sale.created_at <= end_of_day,
        Sale.status.in_(["completed", "partially_returned", "exchanged", "returned"]),
    )
    res_sales = await db.execute(query_sales)
    count_sales, total_revenue = res_sales.first()

    from app.models.sale_return import SaleReturn
    from app.models.sale_exchange import SaleExchange

    # Adjust revenue for returns and exchanges
    query_refunds = select(func.sum(SaleReturn.total_refund_usd)).where(
        SaleReturn.created_at >= start_of_day,
        SaleReturn.created_at <= end_of_day
    )
    total_refunds = (await db.execute(query_refunds)).scalar() or 0.0

    query_exchange_diff = select(func.sum(SaleExchange.total_difference_usd)).where(
        SaleExchange.created_at >= start_of_day,
        SaleExchange.created_at <= end_of_day
    )
    total_exchange_diff = (await db.execute(query_exchange_diff)).scalar() or 0.0

    total_revenue = (total_revenue or 0.0) - total_refunds + total_exchange_diff

    # 2. Low Stock Products
    from app.models.product import Product

    query_stock = select(func.count(Product.id)).where(
        Product.stock_quantity <= Product.min_stock_level
    )
    res_stock = await db.execute(query_stock)
    low_stock_count = res_stock.scalar()

    # 3. Recent Sales
    query_recent = select(Sale).where(Sale.status.in_(["completed", "partially_returned", "exchanged", "returned"])).order_by(Sale.created_at.desc()).limit(5)
    res_recent = await db.execute(query_recent)
    recent_sales = res_recent.scalars().all()

    sale_ids = [sale.id for sale in recent_sales]
    if sale_ids:
        recent_returns = (await db.execute(select(SaleReturn).where(SaleReturn.sale_id.in_(sale_ids)))).scalars().all()
        recent_exchanges = (await db.execute(select(SaleExchange).where(SaleExchange.sale_id.in_(sale_ids)))).scalars().all()
        
        returns_by_sale = {}
        for r in recent_returns:
            returns_by_sale[r.sale_id] = returns_by_sale.get(r.sale_id, 0.0) + (r.total_refund_usd or 0.0)
            
        exchanges_by_sale = {}
        for e in recent_exchanges:
            exchanges_by_sale[e.sale_id] = exchanges_by_sale.get(e.sale_id, 0.0) + (e.total_difference_usd or 0.0)

        for sale in recent_sales:
            ref = returns_by_sale.get(sale.id, 0.0)
            exc = exchanges_by_sale.get(sale.id, 0.0)
            sale.total_amount_usd = (sale.total_amount_usd or 0.0) - ref + exc

    # 4. Total Customers
    from app.models.web_order import Customer
    query_customers = select(func.count(Customer.id))
    res_customers = await db.execute(query_customers)
    total_customers = res_customers.scalar()

    # 5. Returns & Exchanges Count
    from app.models.sale_return import SaleReturn
    from app.models.sale_exchange import SaleExchange

    query_returns = select(func.count(SaleReturn.id)).where(
        SaleReturn.created_at >= start_of_day,
        SaleReturn.created_at <= end_of_day
    )
    res_returns = await db.execute(query_returns)
    total_returns = res_returns.scalar()

    query_exchanges = select(func.count(SaleExchange.id)).where(
        SaleExchange.created_at >= start_of_day,
        SaleExchange.created_at <= end_of_day
    )
    res_exchanges = await db.execute(query_exchanges)
    total_exchanges = res_exchanges.scalar()

    return {
        "sales_count_today": count_sales or 0,
        "revenue_today": total_revenue or 0.0,
        "low_stock_count": low_stock_count or 0,
        "recent_sales": recent_sales,
        "total_customers": total_customers or 0,
        "total_returns": total_returns or 0,
        "total_exchanges": total_exchanges or 0,
    }


@router.get("/dashboard/chart")
async def get_sales_chart(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """
    Get sales data for the last 7 days.
    """
    from datetime import datetime, timedelta

    end_date = datetime.now().date()
    start_date = end_date - timedelta(days=6)

    # Group by date
    query = (
        select(
            cast(Sale.created_at, Date).label("date"),
            func.sum(Sale.total_amount_usd).label("total"),
        )
        .where(Sale.created_at >= start_date, Sale.status.in_(["completed", "partially_returned", "exchanged", "returned"]))
        .group_by(cast(Sale.created_at, Date))
        .order_by(cast(Sale.created_at, Date))
    )

    result = await db.execute(query)
    rows = result.all()

    # Fill missing days
    data = {}
    for row in rows:
        data[row.date.isoformat()] = row.total

    chart_data = []
    current = start_date
    while current <= end_date:
        date_str = current.isoformat()
        chart_data.append(
            {
                "date": date_str,  # Format: YYYY-MM-DD
                "day": current.strftime("%a"),  # Mon, Tue...
                "total": data.get(date_str, 0),
            }
        )
        current += timedelta(days=1)

    return chart_data


@router.get("/rankings")
async def get_rankings(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """
    Get rankings for products (top/low sellers) and users.
    """
    from app.models.sale_item import SaleItem
    from app.models.user import User as UserModel
    from sqlalchemy import desc, asc

    # Base conditions for completed sales
    base_sale_filter = select(Sale.id).where(Sale.status == "completed")
    if start_date:
        base_sale_filter = base_sale_filter.where(func.date(Sale.created_at) >= start_date)
    if end_date:
        base_sale_filter = base_sale_filter.where(func.date(Sale.created_at) <= end_date)
    
    sale_ids_subquery = base_sale_filter.subquery()

    # 1. Top Products (Most Sold by Quantity)
    top_products_query = (
        select(
            Product.id,
            Product.name,
            func.sum(SaleItem.quantity).label("total_sold")
        )
        .join(SaleItem, Product.id == SaleItem.product_id)
        .where(SaleItem.sale_id.in_(select(sale_ids_subquery.c.id)))
        .group_by(Product.id, Product.name)
        .order_by(desc("total_sold"))
        .limit(10)
    )
    
    top_products_res = await db.execute(top_products_query)
    top_products = [
        {"id": row.id, "name": row.name, "value": float(row.total_sold)} 
        for row in top_products_res.all()
    ]

    # 2. Low Products (Least Sold - rotation check)
    low_products_query = (
        select(
            Product.id,
            Product.name,
            func.sum(SaleItem.quantity).label("total_sold")
        )
        .join(SaleItem, Product.id == SaleItem.product_id)
        .where(SaleItem.sale_id.in_(select(sale_ids_subquery.c.id)))
        .group_by(Product.id, Product.name)
        .order_by(asc("total_sold"))
        .limit(10)
    )
    
    low_products_res = await db.execute(low_products_query)
    low_products = [
        {"id": row.id, "name": row.name, "value": float(row.total_sold)} 
        for row in low_products_res.all()
    ]

    # 3. Top Users (Ranking by Sales Amount)
    top_users_query = (
        select(
            UserModel.id,
            UserModel.username,
            func.count(Sale.id).label("transactions"),
            func.sum(Sale.total_amount_usd).label("total_amount")
        )
        .join(Sale, UserModel.id == Sale.user_id)
        .where(Sale.id.in_(select(sale_ids_subquery.c.id)))
        .group_by(UserModel.id, UserModel.username)
        .order_by(desc("total_amount"))
    )
    
    top_users_res = await db.execute(top_users_query)
    top_users = [
        {
            "id": row.id, 
            "username": row.username, 
            "transactions": int(row.transactions), 
            "total_amount": float(row.total_amount or 0)
        } 
        for row in top_users_res.all()
    ]

    return {
        "top_products": top_products,
        "low_products": low_products,
        "top_users": top_users
    }

@router.get("/customers/ranking")
async def get_customers_ranking(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """
    Get ranking of customers by total amount spent and number of orders.
    """
    query = (
        select(
            Customer.id,
            Customer.name,
            func.count(Sale.id).label("total_orders"),
            func.sum(Sale.total_amount_usd).label("total_spent")
        )
        .join(Sale, Customer.id == Sale.customer_id)
        .where(Sale.status == "completed")
    )
    
    if start_date:
        query = query.where(func.date(Sale.created_at) >= start_date)
    if end_date:
        query = query.where(func.date(Sale.created_at) <= end_date)
        
    query = query.group_by(Customer.id, Customer.name).order_by(desc("total_spent"))
    
    result = await db.execute(query)
    return [
        {
            "id": row.id,
            "name": row.name,
            "orders": int(row.total_orders),
            "amount": float(row.total_spent or 0)
        }
        for row in result.all()
    ]

@router.get("/growth/annual")
async def get_annual_growth(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """
    Get sales growth and profit comparison by year in USD, BCV, and USDT rates.
    """
    from app.services.currency import currency_service
    rates = await currency_service.get_latest_rates(db)
    bcv_val = 45.0
    usdt_val = 48.0
    for r in rates:
        if r.currency == "BCV":
            bcv_val = r.rate
        elif r.currency == "USDT":
            usdt_val = r.rate

    # Subquery to calculate profit per sale
    profit_subquery = (
        select(
            SaleItem.sale_id,
            func.sum((SaleItem.unit_price_usd - Product.cost_price) * SaleItem.quantity).label("sale_profit")
        )
        .join(Product, Product.id == SaleItem.product_id)
        .group_by(SaleItem.sale_id)
        .subquery()
    )

    query = (
        select(
            func.extract('year', Sale.created_at).label("year"),
            func.sum(Sale.total_amount_usd).label("total_usd"),
            func.sum(func.coalesce(profit_subquery.c.sale_profit, 0)).label("total_profit")
        )
        .outerjoin(profit_subquery, profit_subquery.c.sale_id == Sale.id)
        .where(Sale.status.in_(["completed", "credit", "partially_returned", "exchanged", "returned"]))
        .group_by(func.extract('year', Sale.created_at))
        .order_by("year")
    )
    
    result = await db.execute(query)
    sales_by_year = result.all()
    
    from app.models.sale_return import SaleReturn
    from app.models.sale_exchange import SaleExchange
    from app.models.expense import Expense
    from app.models.delivery import Delivery
    
    returns_query = select(func.extract('year', SaleReturn.created_at).label("year"), func.sum(SaleReturn.total_refund_usd).label("total_refund")).group_by(func.extract('year', SaleReturn.created_at))
    returns_res = await db.execute(returns_query)
    returns_by_year = {int(r.year): float(r.total_refund or 0) for r in returns_res.all()}
    
    exchanges_query = select(func.extract('year', SaleExchange.created_at).label("year"), func.sum(SaleExchange.total_difference_usd).label("total_diff")).group_by(func.extract('year', SaleExchange.created_at))
    exchanges_res = await db.execute(exchanges_query)
    exchanges_by_year = {int(r.year): float(r.total_diff or 0) for r in exchanges_res.all()}

    expenses_query = select(func.extract('year', Expense.expense_date).label("year"), func.sum(Expense.amount_usd).label("total_exp")).group_by(func.extract('year', Expense.expense_date))
    expenses_by_year = {int(r.year): float(r.total_exp or 0) for r in (await db.execute(expenses_query)).all()}

    del_query = select(func.extract('year', Delivery.created_at).label("year"), func.sum(Delivery.cost_usd).label("total_del")).where(Delivery.status != "cancelled", Delivery.cost_usd > 0).group_by(func.extract('year', Delivery.created_at))
    del_by_year = {int(r.year): float(r.total_del or 0) for r in (await db.execute(del_query)).all()}
    
    growth_data = []
    for row in sales_by_year:
        year = int(row.year)
        total_usd = float(row.total_usd or 0)
        year_expenses = expenses_by_year.get(year, 0.0) + del_by_year.get(year, 0.0)
        total_profit = float(row.total_profit or 0) - year_expenses
        
        total_usd = total_usd - returns_by_year.get(year, 0.0) + exchanges_by_year.get(year, 0.0)
        
        growth_data.append({
            "year": year,
            "total_usd": total_usd,
            "total_bs_bcv": total_usd * bcv_val,
            "total_bs_usdt": total_usd * usdt_val,
            "expenses_usd": year_expenses,
            "profit_usd": total_profit,
            "profit_bs_bcv": total_profit * bcv_val,
            "profit_bs_usdt": total_profit * usdt_val
        })
        
    return growth_data


@router.get("/growth/monthly")
async def get_monthly_growth(
    year: Optional[int] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """
    Get monthly sales and profit for the selected year in USD, BCV, and USDT rates.
    """
    if not year:
        year = datetime.now().year
    
    # Subquery to calculate profit per sale
    profit_subquery = (
        select(
            SaleItem.sale_id,
            func.sum((SaleItem.unit_price_usd - Product.cost_price) * SaleItem.quantity).label("sale_profit")
        )
        .join(Product, Product.id == SaleItem.product_id)
        .group_by(SaleItem.sale_id)
        .subquery()
    )
    
    query = (
        select(
            func.extract('month', Sale.created_at).label("month"),
            func.sum(Sale.total_amount_usd).label("total_usd"),
            func.sum(func.coalesce(profit_subquery.c.sale_profit, 0)).label("total_profit")
        )
        .outerjoin(profit_subquery, profit_subquery.c.sale_id == Sale.id)
        .where(
            Sale.status.in_(["completed", "credit", "partially_returned", "exchanged", "returned"]),
            func.extract('year', Sale.created_at) == year
        )
        .group_by(func.extract('month', Sale.created_at))
        .order_by("month")
    )
    
    result = await db.execute(query)
    sales_by_month = result.all()
    
    from app.models.sale_return import SaleReturn
    from app.models.sale_exchange import SaleExchange
    from app.models.expense import Expense
    from app.models.delivery import Delivery
    
    returns_query = select(func.extract('month', SaleReturn.created_at).label("month"), func.sum(SaleReturn.total_refund_usd).label("total_refund")).where(func.extract('year', SaleReturn.created_at) == year).group_by(func.extract('month', SaleReturn.created_at))
    returns_res = await db.execute(returns_query)
    returns_by_month = {int(r.month): float(r.total_refund or 0) for r in returns_res.all()}
    
    exchanges_query = select(func.extract('month', SaleExchange.created_at).label("month"), func.sum(SaleExchange.total_difference_usd).label("total_diff")).where(func.extract('year', SaleExchange.created_at) == year).group_by(func.extract('month', SaleExchange.created_at))
    exchanges_res = await db.execute(exchanges_query)
    exchanges_by_month = {int(r.month): float(r.total_diff or 0) for r in exchanges_res.all()}

    expenses_query = select(func.extract('month', Expense.expense_date).label("month"), func.sum(Expense.amount_usd).label("total_exp")).where(func.extract('year', Expense.expense_date) == year).group_by(func.extract('month', Expense.expense_date))
    expenses_by_month = {int(r.month): float(r.total_exp or 0) for r in (await db.execute(expenses_query)).all()}

    del_query = select(func.extract('month', Delivery.created_at).label("month"), func.sum(Delivery.cost_usd).label("total_del")).where(func.extract('year', Delivery.created_at) == year, Delivery.status != "cancelled", Delivery.cost_usd > 0).group_by(func.extract('month', Delivery.created_at))
    del_by_month = {int(r.month): float(r.total_del or 0) for r in (await db.execute(del_query)).all()}
    
    from app.services.currency import currency_service
    rates = await currency_service.get_latest_rates(db)
    bcv_val = 45.0
    usdt_val = 48.0
    for r in rates:
        if r.currency == "BCV":
            bcv_val = r.rate
        elif r.currency == "USDT":
            usdt_val = r.rate
            
    months_names = {
        1: "Enero", 2: "Febrero", 3: "Marzo", 4: "Abril", 5: "Mayo", 6: "Junio",
        7: "Julio", 8: "Agosto", 9: "Septiembre", 10: "Octubre", 11: "Noviembre", 12: "Diciembre"
    }
    
    monthly_data = []
    sales_map = {int(row.month): row for row in sales_by_month}
    
    for m in range(1, 13):
        row = sales_map.get(m)
        total_usd = float(row.total_usd or 0) if row else 0.0
        month_expenses = expenses_by_month.get(m, 0.0) + del_by_month.get(m, 0.0)
        total_profit = (float(row.total_profit or 0) if row else 0.0) - month_expenses
        
        total_usd = total_usd - returns_by_month.get(m, 0.0) + exchanges_by_month.get(m, 0.0)
        
        monthly_data.append({
            "month_num": m,
            "month_name": months_names[m],
            "total_usd": total_usd,
            "total_bs_bcv": total_usd * bcv_val,
            "total_bs_usdt": total_usd * usdt_val,
            "expenses_usd": month_expenses,
            "profit_usd": total_profit,
            "profit_bs_bcv": total_profit * bcv_val,
            "profit_bs_usdt": total_profit * usdt_val
        })
        
    return monthly_data


@router.get("/growth/monthly/export")
async def export_monthly_growth_report(
    year: Optional[int] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """
    Export monthly growth report for the selected year as a PDF.
    """
    if not year:
        year = datetime.now().year
        
    monthly_data = await get_monthly_growth(year=year, db=db, current_user=current_user)
    
    buffer = report_service.generate_monthly_growth_pdf(monthly_data, year)
    
    filename = f"Reporte_Mensual_{year}_{date.today()}.pdf"
    return Response(
        content=buffer.getvalue(),
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename={filename}"}
    )


@router.get("/rankings/export")
async def export_rankings_report(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """
    Export all rankings and performance metrics as a single PDF.
    """
    from app.models.sale_item import SaleItem
    from app.models.user import User as UserModel
    from app.models.provider import Provider
    from app.models.purchase_order import PurchaseOrder
    
    base_sale_filter = select(Sale.id).where(Sale.status == "completed")
    if start_date:
        base_sale_filter = base_sale_filter.where(func.date(Sale.created_at) >= start_date)
    if end_date:
        base_sale_filter = base_sale_filter.where(func.date(Sale.created_at) <= end_date)
    
    sale_ids_subquery = base_sale_filter.subquery()

    # Top Products
    top_products_query = (
        select(Product.id, Product.name, func.sum(SaleItem.quantity).label("total_sold"))
        .join(SaleItem, Product.id == SaleItem.product_id)
        .where(SaleItem.sale_id.in_(select(sale_ids_subquery.c.id)))
        .group_by(Product.id, Product.name)
        .order_by(desc("total_sold")).limit(10)
    )
    top_products_res = await db.execute(top_products_query)
    top_products = [{"id": row.id, "name": row.name, "value": float(row.total_sold)} for row in top_products_res.all()]

    # Low Products
    low_products_query = (
        select(Product.id, Product.name, func.sum(SaleItem.quantity).label("total_sold"))
        .join(SaleItem, Product.id == SaleItem.product_id)
        .where(SaleItem.sale_id.in_(select(sale_ids_subquery.c.id)))
        .group_by(Product.id, Product.name)
        .order_by(asc("total_sold")).limit(10)
    )
    low_products_res = await db.execute(low_products_query)
    low_products = [{"id": row.id, "name": row.name, "value": float(row.total_sold)} for row in low_products_res.all()]

    # Top Users
    top_users_query = (
        select(UserModel.id, UserModel.username, func.count(Sale.id).label("transactions"), func.sum(Sale.total_amount_usd).label("total_amount"))
        .join(Sale, UserModel.id == Sale.user_id)
        .where(Sale.id.in_(select(sale_ids_subquery.c.id)))
        .group_by(UserModel.id, UserModel.username)
        .order_by(desc("total_amount"))
    )
    top_users_res = await db.execute(top_users_query)
    top_users = [
        {"id": row.id, "username": row.username, "transactions": int(row.transactions), "total_amount": float(row.total_amount or 0)}
        for row in top_users_res.all()
    ]

    # Top Customers
    top_customers_query = (
        select(Customer.id, Customer.name, func.count(Sale.id).label("total_orders"), func.sum(Sale.total_amount_usd).label("total_spent"))
        .join(Sale, Customer.id == Sale.customer_id)
        .where(Sale.status == "completed")
    )
    if start_date:
        top_customers_query = top_customers_query.where(func.date(Sale.created_at) >= start_date)
    if end_date:
        top_customers_query = top_customers_query.where(func.date(Sale.created_at) <= end_date)
    top_customers_query = top_customers_query.group_by(Customer.id, Customer.name).order_by(desc("total_spent")).limit(10)
    top_customers_res = await db.execute(top_customers_query)
    top_customers = [
        {"id": row.id, "name": row.name, "orders": int(row.total_orders), "amount": float(row.total_spent or 0)}
        for row in top_customers_res.all()
    ]

    # Top Providers
    providers_query = (
        select(
            Provider.id,
            Provider.name,
            func.count(PurchaseOrder.id).label("total_orders"),
            func.sum(case((PurchaseOrder.status == "completed", 1), else_=0)).label("completed_orders")
        )
        .join(PurchaseOrder, Provider.id == PurchaseOrder.provider_id)
        .group_by(Provider.id, Provider.name)
        .order_by(desc("completed_orders"))
    )
    providers_res = await db.execute(providers_query)
    top_providers = [
        {
            "id": row.id,
            "name": row.name,
            "total_orders": int(row.total_orders),
            "completed_orders": int(row.completed_orders),
            "reliability": (row.completed_orders / row.total_orders * 100) if row.total_orders > 0 else 0
        }
        for row in providers_res.all()
    ]

    rankings_data = {
        "top_products": top_products,
        "low_products": low_products,
        "top_users": top_users,
        "top_customers": top_customers,
        "top_providers": top_providers
    }

    date_range_str = f"{start_date or 'Inicio'} - {end_date or 'Hoy'}"
    buffer = report_service.generate_rankings_pdf(rankings_data, date_range_str)
    
    filename = f"Reporte_Rankings_{date.today()}.pdf"
    return Response(
        content=buffer.getvalue(),
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename={filename}"}
    )

@router.get("/providers/performance")
async def get_providers_performance(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN, UserRole.INVENTORY_MANAGER])),
):
    """
    Get provider performance based on purchase orders.
    """
    from app.models.provider import Provider
    from app.models.purchase_order import PurchaseOrder
    
    query = (
        select(
            Provider.id,
            Provider.name,
            func.count(PurchaseOrder.id).label("total_orders"),
            func.sum(case((PurchaseOrder.status == "completed", 1), else_=0)).label("completed_orders")
        )
        .join(PurchaseOrder, Provider.id == PurchaseOrder.provider_id)
        .group_by(Provider.id, Provider.name)
        .order_by(desc("completed_orders"))
    )
    
    result = await db.execute(query)
    return [
        {
            "id": row.id,
            "name": row.name,
            "total_orders": int(row.total_orders),
            "completed_orders": int(row.completed_orders),
            "reliability": (row.completed_orders / row.total_orders * 100) if row.total_orders > 0 else 0
        }
        for row in result.all()
    ]


@router.get("/cash-close")
async def export_cash_close_report(
    date_str: Optional[str] = Query(None, description="Fecha en formato YYYY-MM-DD"),
    format: str = Query("pdf", enum=["pdf", "excel"]),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    from datetime import time
    if date_str:
        try:
            target_date = datetime.strptime(date_str, "%Y-%m-%d").date()
        except ValueError:
            target_date = datetime.now().date()
    else:
        target_date = datetime.now().date()

    start_of_day = datetime.combine(target_date, time.min)
    end_of_day = datetime.combine(target_date, time.max)

    stmt = (
        select(Sale)
        .options(
            selectinload(Sale.payments),
            selectinload(Sale.items).selectinload(SaleItem.product)
        )
        .where(
            Sale.created_at >= start_of_day,
            Sale.created_at <= end_of_day,
            Sale.status.in_(["completed", "partially_returned", "exchanged", "returned"])
        )
    )
    res = await db.execute(stmt)
    sales = res.scalars().all()

    total_sales_count = len(sales)
    total_revenue_usd = sum((s.total_amount_usd or 0.0) for s in sales)
    total_tax_usd = sum((s.total_tax_usd or 0.0) for s in sales)
    
    total_profit_usd = 0.0
    for s in sales:
        sale_profit = 0.0
        for item in s.items:
            cost = item.product.cost_price if item.product else 0.0
            sale_profit += (item.unit_price_usd - cost) * item.quantity
        total_profit_usd += sale_profit

    from app.models.sale_return import SaleReturn, SaleReturnItem
    from app.models.sale_exchange import SaleExchange, SaleExchangeItemOut, SaleExchangeItemIn

    # Adjust revenue and profit for returns and exchanges
    returns_stmt = select(SaleReturn).where(SaleReturn.created_at >= start_of_day, SaleReturn.created_at <= end_of_day).options(selectinload(SaleReturn.items).selectinload(SaleReturnItem.product))
    for r in (await db.execute(returns_stmt)).scalars().all():
        total_revenue_usd -= (r.total_refund_usd or 0.0)
        for r_item in r.items:
            cost = r_item.product.cost_price if r_item.product else 0.0
            total_profit_usd -= (r_item.unit_price_usd - cost) * r_item.quantity

    ex_stmt = select(SaleExchange).where(SaleExchange.created_at >= start_of_day, SaleExchange.created_at <= end_of_day).options(selectinload(SaleExchange.items_out).selectinload(SaleExchangeItemOut.product), selectinload(SaleExchange.items_in).selectinload(SaleExchangeItemIn.product))
    for ex in (await db.execute(ex_stmt)).scalars().all():
        total_revenue_usd += (ex.total_difference_usd or 0.0)
        for item_out in ex.items_out:
            cost = item_out.product.cost_price if item_out.product else 0.0
            total_profit_usd -= (item_out.unit_price_usd - cost) * item_out.quantity
        for item_in in ex.items_in:
            cost = item_in.product.cost_price if item_in.product else 0.0
            total_profit_usd += (item_in.unit_price_usd - cost) * item_in.quantity

    payment_methods_info = {
        "efectivo_usd": {"name": "Efectivo (USD)", "count": 0, "amount": 0.0, "amount_usd": 0.0, "currency": "USD"},
        "efectivo_ves": {"name": "Efectivo (VES)", "count": 0, "amount": 0.0, "amount_usd": 0.0, "currency": "VES"},
        "pago_movil": {"name": "Pago Móvil (VES)", "count": 0, "amount": 0.0, "amount_usd": 0.0, "currency": "VES"},
        "punto": {"name": "Punto de Venta (VES)", "count": 0, "amount": 0.0, "amount_usd": 0.0, "currency": "VES"},
        "biopago": {"name": "Biopago (VES)", "count": 0, "amount": 0.0, "amount_usd": 0.0, "currency": "VES"},
        "paypal": {"name": "PayPal (USD)", "count": 0, "amount": 0.0, "amount_usd": 0.0, "currency": "USD"},
        "binance": {"name": "Binance Pay (USD)", "count": 0, "amount": 0.0, "amount_usd": 0.0, "currency": "USD"},
        "zinli": {"name": "Zinli (USD)", "count": 0, "amount": 0.0, "amount_usd": 0.0, "currency": "USD"},
        "zelle": {"name": "Zelle (USD)", "count": 0, "amount": 0.0, "amount_usd": 0.0, "currency": "USD"},
        "cashea": {"name": "Cashea (VES)", "count": 0, "amount": 0.0, "amount_usd": 0.0, "currency": "VES"},
        "airtm": {"name": "Airtm (USD)", "count": 0, "amount": 0.0, "amount_usd": 0.0, "currency": "USD"},
    }

    for s in sales:
        for p in s.payments:
            is_refund = False
            method_str = p.method
            if method_str.startswith("Refund_"):
                is_refund = True
                method_str = method_str.replace("Refund_", "")

            method_key = method_str.lower()
            if "efectivo" in method_key:
                if p.currency.upper() == "USD":
                    key = "efectivo_usd"
                else:
                    key = "efectivo_ves"
            elif "pago" in method_key or "movil" in method_key:
                key = "pago_movil"
            elif "punto" in method_key or "tarjeta" in method_key or "pos" in method_key:
                key = "punto"
            elif "biopago" in method_key:
                key = "biopago"
            elif "paypal" in method_key:
                key = "paypal"
            elif "binance" in method_key:
                key = "binance"
            elif "zinli" in method_key:
                key = "zinli"
            elif "airtm" in method_key:
                key = "airtm"
            elif "zelle" in method_key:
                key = "zelle"
            elif "cashea" in method_key:
                key = "cashea"
            else:
                key = None
            
            if key and key in payment_methods_info:
                if is_refund:
                    payment_methods_info[key]["amount"] -= p.amount
                    payment_methods_info[key]["amount_usd"] -= p.amount_usd_equivalent
                else:
                    payment_methods_info[key]["count"] += 1
                    payment_methods_info[key]["amount"] += p.amount
                    payment_methods_info[key]["amount_usd"] += p.amount_usd_equivalent
            elif key is None:
                dyn_key = method_str
                if dyn_key not in payment_methods_info:
                    payment_methods_info[dyn_key] = {
                        "name": method_str.capitalize(),
                        "count": 0,
                        "amount": 0.0,
                        "amount_usd": 0.0,
                        "currency": p.currency.upper()
                    }
                if is_refund:
                    payment_methods_info[dyn_key]["amount"] -= p.amount
                    payment_methods_info[dyn_key]["amount_usd"] -= p.amount_usd_equivalent
                else:
                    payment_methods_info[dyn_key]["count"] += 1
                    payment_methods_info[dyn_key]["amount"] += p.amount
                    payment_methods_info[dyn_key]["amount_usd"] += p.amount_usd_equivalent

    # Integrar Abonos de Fiados (CreditPayment) y Gastos Operativos (Expense) del día
    from app.models.credit import CreditPayment
    from app.models.expense import Expense

    cp_stmt = select(CreditPayment).where(
        CreditPayment.created_at >= start_of_day,
        CreditPayment.created_at <= end_of_day,
    )
    for cp in (await db.execute(cp_stmt)).scalars().all():
        dyn_key = f"abono_{(cp.payment_method or 'otro').lower().replace(' ', '_')}"
        if dyn_key not in payment_methods_info:
            payment_methods_info[dyn_key] = {
                "name": f"{cp.payment_method} (Abono Fiado)",
                "count": 0,
                "amount": 0.0,
                "amount_usd": 0.0,
                "currency": (cp.currency or "USD").upper(),
            }
        raw_amt = cp.amount_bs if (cp.currency or "USD").upper() == "VES" else cp.amount_usd
        payment_methods_info[dyn_key]["count"] += 1
        payment_methods_info[dyn_key]["amount"] += float(raw_amt or 0.0)
        payment_methods_info[dyn_key]["amount_usd"] += float(cp.amount_usd or 0.0)

    exp_stmt = select(Expense).where(Expense.expense_date == target_date)
    day_expenses_usd = sum(float(e.amount_usd or 0.0) for e in (await db.execute(exp_stmt)).scalars().all())

    from app.models.delivery import Delivery
    del_stmt = select(Delivery).where(
        Delivery.created_at >= start_of_day,
        Delivery.created_at <= end_of_day,
        Delivery.status != "cancelled",
        Delivery.cost_usd > 0,
    )
    day_delivery_expenses_usd = sum(float(d.cost_usd or 0.0) for d in (await db.execute(del_stmt)).scalars().all())
    day_expenses_usd += day_delivery_expenses_usd
    total_profit_usd -= day_expenses_usd

    cash_data = {
        "total_sales_count": total_sales_count,
        "total_revenue_usd": total_revenue_usd,
        "total_tax_usd": total_tax_usd,
        "total_profit_usd": total_profit_usd,
        "day_expenses_usd": day_expenses_usd,
        "payment_breakdown": [val for val in payment_methods_info.values() if val["count"] > 0 or val["amount"] != 0]
    }

    date_label = target_date.strftime("%d/%m/%Y")

    if format == "excel":
        excel_buffer = report_service.generate_cash_close_excel(cash_data, date_label)
        return Response(
            content=excel_buffer.getvalue(),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=cierre_caja_{target_date.strftime('%Y%m%d')}.xlsx"},
        )

    pdf_buffer = report_service.generate_cash_close_pdf(cash_data, date_label)

    return Response(
        content=pdf_buffer.getvalue(),
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename=cierre_caja_{target_date.strftime('%Y%m%d')}.pdf"},
    )


@router.get("/low-stock/export")
async def export_low_stock_report(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    stmt = select(Product).where(Product.stock_quantity <= Product.min_stock_level).order_by(Product.stock_quantity.asc())
    res = await db.execute(stmt)
    products = res.scalars().all()

    products_data = []
    for p in products:
        provider_name = "Sin Proveedor"
        from app.models.purchase_item import PurchaseItem
        from app.models.purchase_order import PurchaseOrder
        from app.models.provider import Provider
        
        prov_stmt = (
            select(Provider.name)
            .join(PurchaseOrder, PurchaseOrder.provider_id == Provider.id)
            .join(PurchaseItem, PurchaseItem.purchase_id == PurchaseOrder.id)
            .where(PurchaseItem.product_id == p.id, PurchaseOrder.status == "received")
            .order_by(PurchaseOrder.created_at.desc())
            .limit(1)
        )
        prov_res = await db.execute(prov_stmt)
        latest_prov = prov_res.scalar_one_or_none()
        if latest_prov:
            provider_name = latest_prov

        refill_qty = max(10, (p.min_stock_level * 3) - p.stock_quantity)
        
        products_data.append({
            "barcode": p.barcode,
            "name": p.name,
            "stock": p.stock_quantity,
            "min_stock": p.min_stock_level,
            "suggested_refill": refill_qty,
            "cost_usd": p.cost_price,
            "total_cost_usd": refill_qty * p.cost_price,
            "provider_name": provider_name
        })

    pdf_buffer = report_service.generate_low_stock_pdf(products_data)
    
    return Response(
        content=pdf_buffer.getvalue(),
        media_type="application/pdf",
        headers={"Content-Disposition": "inline; filename=alerta_bajo_stock.pdf"},
    )


@router.get("/deliveries")
async def export_deliveries_report(
    start_date: Optional[str] = Query(None, description="Fecha de inicio YYYY-MM-DD"),
    end_date: Optional[str] = Query(None, description="Fecha de fin YYYY-MM-DD"),
    delivery_user_id: Optional[int] = Query(None, description="ID del repartidor para filtrar"),
    status_filter: Optional[str] = Query(None, description="Estado del envío"),
    db: AsyncSession = Depends(deps.get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN, UserRole.WORKER])),
):
    from datetime import time
    from app.models.delivery import Delivery
    from sqlalchemy.orm import selectinload
    
    query = select(Delivery).options(selectinload(Delivery.delivery_user), selectinload(Delivery.provider)).order_by(Delivery.created_at.desc())
    
    if start_date:
        try:
            sd = datetime.strptime(start_date, "%Y-%m-%d").date()
            query = query.where(Delivery.created_at >= datetime.combine(sd, time.min))
        except ValueError:
            pass
            
    if end_date:
        try:
            ed = datetime.strptime(end_date, "%Y-%m-%d").date()
            query = query.where(Delivery.created_at <= datetime.combine(ed, time.max))
        except ValueError:
            pass
            
    if delivery_user_id is not None:
        query = query.where(Delivery.delivery_user_id == delivery_user_id)
        
    if status_filter:
        query = query.where(Delivery.status == status_filter)
        
    result = await db.execute(query)
    deliveries = result.scalars().all()
    
    # Calculate stats
    total_trips = len(deliveries)
    completed_trips = sum(1 for d in deliveries if d.status == "completed")
    pending_trips = sum(1 for d in deliveries if d.status in ("pending", "in_transit"))
    total_cost_usd = sum(d.cost_usd or 0.0 for d in deliveries)
    
    summary_stats = {
        "total_trips": total_trips,
        "completed_trips": completed_trips,
        "pending_trips": pending_trips,
        "total_cost_usd": total_cost_usd
    }
    
    # Format data for PDF
    import json as json_lib
    
    status_labels = {
        "pending": "Pendiente",
        "in_transit": "En Ruta",
        "completed": "Completado",
        "cancelled": "Cancelado"
    }
    
    deliveries_data = []
    for d in deliveries:
        created_str = d.created_at.strftime("%d/%m/%Y %H:%M") if d.created_at else "-"
        completed_str = d.completed_at.strftime("%d/%m/%Y %H:%M") if d.completed_at else "-"
        
        # Parse items_detail JSON into readable text: "Producto x Cantidad"
        items_text = "-"
        if d.items_detail:
            try:
                items_list = json_lib.loads(d.items_detail)
                if isinstance(items_list, list) and len(items_list) > 0:
                    items_text = ", ".join(
                        f"{item.get('name', 'Producto')} x{item.get('quantity', 1)}"
                        for item in items_list
                    )
                else:
                    items_text = d.items_detail
            except (json_lib.JSONDecodeError, TypeError):
                items_text = d.items_detail or "-"
        
        provider_name = d.provider.name if d.provider else "Sin Proveedor"
        repartidor_name = d.delivery_user.username if d.delivery_user else "Sin Asignar"
            
        deliveries_data.append({
            "id": d.id,
            "description": d.description,
            "address": d.address,
            "items_detail": items_text,
            "cost_usd": d.cost_usd or 0.0,
            "status": status_labels.get(d.status, d.status),
            "provider_name": provider_name,
            "delivery_user_name": repartidor_name,
            "created_at": created_str,
            "completed_at": completed_str
        })
        
    pdf_buffer = report_service.generate_deliveries_pdf(deliveries_data, summary_stats)
    
    return Response(
        content=pdf_buffer.getvalue(),
        media_type="application/pdf",
        headers={"Content-Disposition": "inline; filename=reporte_entregas.pdf"},
    )

@router.get("/profitability/export")
async def export_profitability_report(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    format: str = Query("pdf", enum=["pdf", "excel"]),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """
    Export product profitability and sales performance report.
    """
    try:
        query = (
            select(
                SaleItem.product_id,
                Product.name,
                Product.barcode,
                Product.cost_price,
                func.sum(SaleItem.quantity).label("quantity"),
                func.sum(SaleItem.unit_price_usd * SaleItem.quantity).label("revenue")
            )
            .join(Sale, SaleItem.sale_id == Sale.id)
            .join(Product, SaleItem.product_id == Product.id)
            .where(Sale.status == "completed")
        )

        if start_date:
            query = query.where(func.date(Sale.created_at) >= start_date)
        if end_date:
            query = query.where(func.date(Sale.created_at) <= end_date)

        query = query.group_by(
            SaleItem.product_id,
            Product.name,
            Product.barcode,
            Product.cost_price
        )

        res = await db.execute(query)
        rows = res.all()

        products_data = []
        total_qty = 0
        total_revenue = 0.0
        total_cost = 0.0
        total_profit = 0.0

        for row in rows:
            qty = float(row.quantity or 0)
            revenue = float(row.revenue or 0.0)
            cost_unit = float(row.cost_price or 0.0)
            
            prod_cost_total = cost_unit * qty
            profit = revenue - prod_cost_total
            margin = (profit / revenue * 100.0) if revenue > 0 else 0.0
            price_unit = revenue / qty if qty > 0 else 0.0

            products_data.append({
                "product_id": row.product_id,
                "name": row.name,
                "barcode": row.barcode or "N/A",
                "quantity": qty,
                "cost": cost_unit,
                "price": price_unit,
                "revenue": revenue,
                "profit": profit,
                "margin": margin
            })

            total_qty += qty
            total_revenue += revenue
            total_cost += prod_cost_total
            total_profit += profit

        products_data.sort(key=lambda x: x["profit"], reverse=True)

        avg_margin = (total_profit / total_revenue * 100.0) if total_revenue > 0 else 0.0

        summary = {
            "total_qty": total_qty,
            "total_revenue": total_revenue,
            "total_cost": total_cost,
            "total_profit": total_profit,
            "avg_margin": avg_margin
        }

        date_range_str = f"{start_date or 'Inicio'} - {end_date or 'Hoy'}"

        if format == "excel":
            buffer = report_service.generate_profitability_excel(products_data, summary)
            filename = f"Reporte_Rentabilidad_{date.today()}.xlsx"
            return Response(
                content=buffer.getvalue(),
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": f"attachment; filename={filename}"}
            )

        buffer = report_service.generate_profitability_pdf(products_data, summary, date_range_str)
        filename = f"Reporte_Rentabilidad_{date.today()}.pdf"
        return Response(
            content=buffer.getvalue(),
            media_type="application/pdf",
            headers={"Content-Disposition": f"inline; filename={filename}"}
        )

    except Exception as e:
        import traceback
        traceback.print_exc()
        return Response(content=f"Error fatal: {str(e)}", status_code=500)



# ==========================================
# ESTADOS FINANCIEROS (PDF Y EXCEL)
# ==========================================

@router.get("/financial/income-statement/export")
async def export_income_statement(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    format: str = Query("pdf", enum=["pdf", "excel"]),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el Estado de Resultados (Ganancias y Pérdidas) en PDF o Excel."""
    from app.services.financial_report_service import FinancialReportService

    if format == "excel":
        content = await FinancialReportService.generate_income_statement_excel(db, start_date, end_date)
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=Estado_Resultados_{date.today()}.xlsx"},
        )
    content = await FinancialReportService.generate_income_statement_pdf(db, start_date, end_date)
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename=Estado_Resultados_{date.today()}.pdf"},
    )


@router.get("/financial/balance-sheet/export")
async def export_balance_sheet(
    end_date: Optional[date] = None,
    format: str = Query("pdf", enum=["pdf", "excel"]),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el Balance General Simplificado en PDF o Excel."""
    from app.services.financial_report_service import FinancialReportService

    if format == "excel":
        content = await FinancialReportService.generate_balance_sheet_excel(db, end_date)
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=Balance_General_{date.today()}.xlsx"},
        )
    content = await FinancialReportService.generate_balance_sheet_pdf(db, end_date)
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename=Balance_General_{date.today()}.pdf"},
    )


@router.get("/financial/cash-flow/export")
async def export_cash_flow(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    format: str = Query("pdf", enum=["pdf", "excel"]),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el Estado de Flujo de Efectivo en PDF o Excel."""
    from app.services.financial_report_service import FinancialReportService

    if format == "excel":
        content = await FinancialReportService.generate_cash_flow_excel(db, start_date, end_date)
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=Flujo_Efectivo_{date.today()}.xlsx"},
        )
    content = await FinancialReportService.generate_cash_flow_pdf(db, start_date, end_date)
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename=Flujo_Efectivo_{date.today()}.pdf"},
    )



# ==========================================
# MANUALES EN PDF (INSTALACIÓN Y USUARIO)
# ==========================================

@router.get("/manuals/installation")
async def download_installation_manual(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_active_user),
):
    """Genera y descarga el Manual Técnico de Instalación en PDF."""
    from app.services.manual_pdf_service import ManualPdfService

    cfg = await SettingController.get_resolved_config(db)
    content = ManualPdfService.generate_installation_manual_pdf(
        cfg.business_info.name, cfg.business_info.rif
    )
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=Manual_Tecnico_Instalacion.pdf"},
    )


@router.get("/manuals/user")
async def download_user_manual(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_active_user),
):
    """Genera y descarga el Manual de Usuario Final en PDF."""
    from app.services.manual_pdf_service import ManualPdfService

    cfg = await SettingController.get_resolved_config(db)
    content = ManualPdfService.generate_user_manual_pdf(
        cfg.business_info.name, cfg.business_info.rif
    )
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=Manual_Usuario_Final.pdf"},
    )



@router.get("/credits/export")
async def export_credits_report(
    format: str = Query("pdf", pattern="^(pdf|excel)$"),
    status_filter: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el reporte de Cuentas por Cobrar (Fiados) en PDF o Excel."""
    from app.services.operational_report_service import OperationalReportService

    content = await OperationalReportService.generate_credits_report(
        db, fmt=format, status_filter=status_filter
    )
    ext = "pdf" if format == "pdf" else "xlsx"
    media = (
        "application/pdf"
        if format == "pdf"
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    return Response(
        content=content,
        media_type=media,
        headers={"Content-Disposition": f"attachment; filename=Reporte_Fiados.{ext}"},
    )


@router.get("/expenses/export")
async def export_expenses_report(
    format: str = Query("pdf", pattern="^(pdf|excel)$"),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    category: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el reporte de Gastos Operativos en PDF o Excel."""
    from app.services.operational_report_service import OperationalReportService

    content = await OperationalReportService.generate_expenses_report(
        db, fmt=format, start_date=start_date, end_date=end_date, category=category
    )
    ext = "pdf" if format == "pdf" else "xlsx"
    media = (
        "application/pdf"
        if format == "pdf"
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    return Response(
        content=content,
        media_type=media,
        headers={"Content-Disposition": f"attachment; filename=Reporte_Gastos.{ext}"},
    )


@router.get("/cash-sessions/export")
async def export_cash_sessions_report(
    format: str = Query("pdf", pattern="^(pdf|excel)$"),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el reporte de Arqueos de Caja por Turno en PDF o Excel."""
    from app.services.operational_report_service import OperationalReportService

    content = await OperationalReportService.generate_cash_sessions_report(
        db, fmt=format, start_date=start_date, end_date=end_date
    )
    ext = "pdf" if format == "pdf" else "xlsx"
    media = (
        "application/pdf"
        if format == "pdf"
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    return Response(
        content=content,
        media_type=media,
        headers={"Content-Disposition": f"attachment; filename=Reporte_Arqueos_Caja.{ext}"},
    )

@router.get("/returns/export")
async def export_returns_report(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    format: str = Query("pdf", enum=["pdf", "excel"]),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    try:
        from app.models.sale_return import SaleReturn
        from app.models.sale_exchange import SaleExchange
        from sqlalchemy.orm import selectinload
        from datetime import time

        returns_query = select(SaleReturn).options(selectinload(SaleReturn.items)).order_by(SaleReturn.created_at.desc())
        exchanges_query = select(SaleExchange).options(selectinload(SaleExchange.items_in), selectinload(SaleExchange.items_out)).order_by(SaleExchange.created_at.desc())

        if start_date:
            dt_start = datetime.combine(start_date, time.min)
            returns_query = returns_query.where(SaleReturn.created_at >= dt_start)
            exchanges_query = exchanges_query.where(SaleExchange.created_at >= dt_start)
        
        if end_date:
            dt_end = datetime.combine(end_date, time.max)
            returns_query = returns_query.where(SaleReturn.created_at <= dt_end)
            exchanges_query = exchanges_query.where(SaleExchange.created_at <= dt_end)

        returns_res = await db.execute(returns_query)
        exchanges_res = await db.execute(exchanges_query)

        returns = returns_res.scalars().all()
        exchanges = exchanges_res.scalars().all()

        returns_data = []
        for r in returns:
            items_str = ", ".join([f"{i.product_name} x{i.quantity}" for i in r.items])
            returns_data.append({
                "id": r.id,
                "type": "Devolución",
                "date": r.created_at.strftime("%d/%m/%Y %H:%M") if r.created_at else "-",
                "sale_id": r.sale_id,
                "items": items_str,
                "amount": -r.total_refund_usd,
                "reason": r.reason or "Sin razón",
                "status": r.status,
                "created_at": r.created_at
            })

        for e in exchanges:
            out_str = ", ".join([f"{i.product_name} x{i.quantity}" for i in e.items_out])
            in_str = ", ".join([f"{i.product_name} x{i.quantity}" for i in e.items_in])
            items_str = f"Devuelto: [{out_str}] -> Llevado: [{in_str}]"
            returns_data.append({
                "id": e.id,
                "type": "Cambio",
                "date": e.created_at.strftime("%d/%m/%Y %H:%M") if e.created_at else "-",
                "sale_id": e.sale_id,
                "items": items_str,
                "amount": e.total_difference_usd,
                "reason": e.reason or "Sin razón",
                "status": e.status,
                "created_at": e.created_at
            })

        # Sort by date descending
        returns_data.sort(key=lambda x: x["created_at"], reverse=True)

        if format == "excel":
            buffer = report_service.generate_returns_excel(returns_data)
            filename = f"Reporte_Devoluciones_{date.today()}.xlsx"
            return Response(
                content=buffer.getvalue(),
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": f"attachment; filename={filename}"}
            )
        
        buffer = report_service.generate_returns_pdf(returns_data)
        filename = f"Reporte_Devoluciones_{date.today()}.pdf"
        return Response(
            content=buffer.getvalue(),
            media_type="application/pdf",
            headers={"Content-Disposition": f"inline; filename={filename}"}
        )
    except Exception as e:
        import traceback
        traceback.print_exc()
        return Response(content=f"Error fatal: {str(e)}", status_code=500)



# ==========================================
# ESTADOS FINANCIEROS (PDF Y EXCEL)
# ==========================================

@router.get("/financial/income-statement/export")
async def export_income_statement(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    format: str = Query("pdf", enum=["pdf", "excel"]),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el Estado de Resultados (Ganancias y Pérdidas) en PDF o Excel."""
    from app.services.financial_report_service import FinancialReportService

    if format == "excel":
        content = await FinancialReportService.generate_income_statement_excel(db, start_date, end_date)
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=Estado_Resultados_{date.today()}.xlsx"},
        )
    content = await FinancialReportService.generate_income_statement_pdf(db, start_date, end_date)
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename=Estado_Resultados_{date.today()}.pdf"},
    )


@router.get("/financial/balance-sheet/export")
async def export_balance_sheet(
    end_date: Optional[date] = None,
    format: str = Query("pdf", enum=["pdf", "excel"]),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el Balance General Simplificado en PDF o Excel."""
    from app.services.financial_report_service import FinancialReportService

    if format == "excel":
        content = await FinancialReportService.generate_balance_sheet_excel(db, end_date)
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=Balance_General_{date.today()}.xlsx"},
        )
    content = await FinancialReportService.generate_balance_sheet_pdf(db, end_date)
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename=Balance_General_{date.today()}.pdf"},
    )


@router.get("/financial/cash-flow/export")
async def export_cash_flow(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    format: str = Query("pdf", enum=["pdf", "excel"]),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el Estado de Flujo de Efectivo en PDF o Excel."""
    from app.services.financial_report_service import FinancialReportService

    if format == "excel":
        content = await FinancialReportService.generate_cash_flow_excel(db, start_date, end_date)
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=Flujo_Efectivo_{date.today()}.xlsx"},
        )
    content = await FinancialReportService.generate_cash_flow_pdf(db, start_date, end_date)
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename=Flujo_Efectivo_{date.today()}.pdf"},
    )



# ==========================================
# MANUALES EN PDF (INSTALACIÓN Y USUARIO)
# ==========================================

@router.get("/manuals/installation")
async def download_installation_manual(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_active_user),
):
    """Genera y descarga el Manual Técnico de Instalación en PDF."""
    from app.services.manual_pdf_service import ManualPdfService

    cfg = await SettingController.get_resolved_config(db)
    content = ManualPdfService.generate_installation_manual_pdf(
        cfg.business_info.name, cfg.business_info.rif
    )
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=Manual_Tecnico_Instalacion.pdf"},
    )


@router.get("/manuals/user")
async def download_user_manual(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_active_user),
):
    """Genera y descarga el Manual de Usuario Final en PDF."""
    from app.services.manual_pdf_service import ManualPdfService

    cfg = await SettingController.get_resolved_config(db)
    content = ManualPdfService.generate_user_manual_pdf(
        cfg.business_info.name, cfg.business_info.rif
    )
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=Manual_Usuario_Final.pdf"},
    )



@router.get("/credits/export")
async def export_credits_report(
    format: str = Query("pdf", pattern="^(pdf|excel)$"),
    status_filter: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el reporte de Cuentas por Cobrar (Fiados) en PDF o Excel."""
    from app.services.operational_report_service import OperationalReportService

    content = await OperationalReportService.generate_credits_report(
        db, fmt=format, status_filter=status_filter
    )
    ext = "pdf" if format == "pdf" else "xlsx"
    media = (
        "application/pdf"
        if format == "pdf"
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    return Response(
        content=content,
        media_type=media,
        headers={"Content-Disposition": f"attachment; filename=Reporte_Fiados.{ext}"},
    )


@router.get("/expenses/export")
async def export_expenses_report(
    format: str = Query("pdf", pattern="^(pdf|excel)$"),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    category: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el reporte de Gastos Operativos en PDF o Excel."""
    from app.services.operational_report_service import OperationalReportService

    content = await OperationalReportService.generate_expenses_report(
        db, fmt=format, start_date=start_date, end_date=end_date, category=category
    )
    ext = "pdf" if format == "pdf" else "xlsx"
    media = (
        "application/pdf"
        if format == "pdf"
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    return Response(
        content=content,
        media_type=media,
        headers={"Content-Disposition": f"attachment; filename=Reporte_Gastos.{ext}"},
    )


@router.get("/cash-sessions/export")
async def export_cash_sessions_report(
    format: str = Query("pdf", pattern="^(pdf|excel)$"),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el reporte de Arqueos de Caja por Turno en PDF o Excel."""
    from app.services.operational_report_service import OperationalReportService

    content = await OperationalReportService.generate_cash_sessions_report(
        db, fmt=format, start_date=start_date, end_date=end_date
    )
    ext = "pdf" if format == "pdf" else "xlsx"
    media = (
        "application/pdf"
        if format == "pdf"
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    return Response(
        content=content,
        media_type=media,
        headers={"Content-Disposition": f"attachment; filename=Reporte_Arqueos_Caja.{ext}"},
    )

@router.get("/web-orders/export")
async def export_web_orders_report(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    format: str = Query("pdf", enum=["pdf", "excel"]),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    try:
        from app.models.web_order import WebOrder
        from datetime import time

        query = select(WebOrder).order_by(WebOrder.created_at.desc())

        if start_date:
            dt_start = datetime.combine(start_date, time.min)
            query = query.where(WebOrder.created_at >= dt_start)
        if end_date:
            dt_end = datetime.combine(end_date, time.max)
            query = query.where(WebOrder.created_at <= dt_end)

        result = await db.execute(query)
        orders = result.scalars().all()

        orders_data = []
        for o in orders:
            cust_data = o.customer_data or {}
            orders_data.append({
                "id": o.id,
                "date": o.created_at.strftime("%d/%m/%Y %H:%M") if o.created_at else "-",
                "customer": cust_data.get("name", "Desconocido"),
                "phone": cust_data.get("phone", ""),
                "payment": o.payment_method or "N/A",
                "total": o.total_estimated_usd,
                "status": o.status
            })

        if format == "excel":
            buffer = report_service.generate_web_orders_excel(orders_data)
            filename = f"Reporte_Pedidos_Web_{date.today()}.xlsx"
            return Response(
                content=buffer.getvalue(),
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": f"attachment; filename={filename}"}
            )
        
        buffer = report_service.generate_web_orders_pdf(orders_data)
        filename = f"Reporte_Pedidos_Web_{date.today()}.pdf"
        return Response(
            content=buffer.getvalue(),
            media_type="application/pdf",
            headers={"Content-Disposition": f"inline; filename={filename}"}
        )
    except Exception as e:
        import traceback
        traceback.print_exc()
        return Response(content=f"Error fatal: {str(e)}", status_code=500)


# ==========================================
# ESTADOS FINANCIEROS (PDF Y EXCEL)
# ==========================================

@router.get("/financial/income-statement/export")
async def export_income_statement(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    format: str = Query("pdf", enum=["pdf", "excel"]),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el Estado de Resultados (Ganancias y Pérdidas) en PDF o Excel."""
    from app.services.financial_report_service import FinancialReportService

    if format == "excel":
        content = await FinancialReportService.generate_income_statement_excel(db, start_date, end_date)
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=Estado_Resultados_{date.today()}.xlsx"},
        )
    content = await FinancialReportService.generate_income_statement_pdf(db, start_date, end_date)
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename=Estado_Resultados_{date.today()}.pdf"},
    )


@router.get("/financial/balance-sheet/export")
async def export_balance_sheet(
    end_date: Optional[date] = None,
    format: str = Query("pdf", enum=["pdf", "excel"]),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el Balance General Simplificado en PDF o Excel."""
    from app.services.financial_report_service import FinancialReportService

    if format == "excel":
        content = await FinancialReportService.generate_balance_sheet_excel(db, end_date)
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=Balance_General_{date.today()}.xlsx"},
        )
    content = await FinancialReportService.generate_balance_sheet_pdf(db, end_date)
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename=Balance_General_{date.today()}.pdf"},
    )


@router.get("/financial/cash-flow/export")
async def export_cash_flow(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    format: str = Query("pdf", enum=["pdf", "excel"]),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el Estado de Flujo de Efectivo en PDF o Excel."""
    from app.services.financial_report_service import FinancialReportService

    if format == "excel":
        content = await FinancialReportService.generate_cash_flow_excel(db, start_date, end_date)
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=Flujo_Efectivo_{date.today()}.xlsx"},
        )
    content = await FinancialReportService.generate_cash_flow_pdf(db, start_date, end_date)
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename=Flujo_Efectivo_{date.today()}.pdf"},
    )


# ==========================================
# MANUALES EN PDF (INSTALACIÓN Y USUARIO)
# ==========================================

@router.get("/manuals/installation")
async def download_installation_manual(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_active_user),
):
    """Genera y descarga el Manual Técnico de Instalación en PDF."""
    from app.services.manual_pdf_service import ManualPdfService

    cfg = await SettingController.get_resolved_config(db)
    content = ManualPdfService.generate_installation_manual_pdf(
        cfg.business_info.name, cfg.business_info.rif
    )
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=Manual_Tecnico_Instalacion.pdf"},
    )


@router.get("/manuals/user")
async def download_user_manual(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_active_user),
):
    """Genera y descarga el Manual de Usuario Final en PDF."""
    from app.services.manual_pdf_service import ManualPdfService

    cfg = await SettingController.get_resolved_config(db)
    content = ManualPdfService.generate_user_manual_pdf(
        cfg.business_info.name, cfg.business_info.rif
    )
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=Manual_Usuario_Final.pdf"},
    )


@router.get("/credits/export")
async def export_credits_report(
    format: str = Query("pdf", pattern="^(pdf|excel)$"),
    status_filter: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el reporte de Cuentas por Cobrar (Fiados) en PDF o Excel."""
    from app.services.operational_report_service import OperationalReportService

    content = await OperationalReportService.generate_credits_report(
        db, fmt=format, status_filter=status_filter
    )
    ext = "pdf" if format == "pdf" else "xlsx"
    media = (
        "application/pdf"
        if format == "pdf"
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    return Response(
        content=content,
        media_type=media,
        headers={"Content-Disposition": f"attachment; filename=Reporte_Fiados.{ext}"},
    )


@router.get("/expenses/export")
async def export_expenses_report(
    format: str = Query("pdf", pattern="^(pdf|excel)$"),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    category: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el reporte de Gastos Operativos en PDF o Excel."""
    from app.services.operational_report_service import OperationalReportService

    content = await OperationalReportService.generate_expenses_report(
        db, fmt=format, start_date=start_date, end_date=end_date, category=category
    )
    ext = "pdf" if format == "pdf" else "xlsx"
    media = (
        "application/pdf"
        if format == "pdf"
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    return Response(
        content=content,
        media_type=media,
        headers={"Content-Disposition": f"attachment; filename=Reporte_Gastos.{ext}"},
    )


@router.get("/cash-sessions/export")
async def export_cash_sessions_report(
    format: str = Query("pdf", pattern="^(pdf|excel)$"),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Exporta el reporte de Arqueos de Caja por Turno en PDF o Excel."""
    from app.services.operational_report_service import OperationalReportService

    content = await OperationalReportService.generate_cash_sessions_report(
        db, fmt=format, start_date=start_date, end_date=end_date
    )
    ext = "pdf" if format == "pdf" else "xlsx"
    media = (
        "application/pdf"
        if format == "pdf"
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    return Response(
        content=content,
        media_type=media,
        headers={"Content-Disposition": f"attachment; filename=Reporte_Arqueos_Caja.{ext}"},
    )
