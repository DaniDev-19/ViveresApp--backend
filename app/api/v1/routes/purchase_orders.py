from typing import List
from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession
from app.api import deps
from app.controllers.purchase_controller import PurchaseController
from app.schemas.purchase_order import PurchaseOrderResponse, PurchaseOrderCreate, PurchaseOrderReceipt
from app.models.user import User, UserRole

router = APIRouter()

@router.get("/", response_model=List[PurchaseOrderResponse])
async def get_purchases(
    response: Response,
    db: AsyncSession = Depends(deps.get_db),
    skip: int = 0,
    limit: int = 100,
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN, UserRole.INVENTORY_MANAGER])),
):
    total = await PurchaseController.count_multi(db)
    response.headers["X-Total-Count"] = str(total)
    return await PurchaseController.get_multi(db, skip=skip, limit=limit)

@router.post("/", response_model=PurchaseOrderResponse, status_code=status.HTTP_201_CREATED)
async def create_purchase_order(
    *,
    db: AsyncSession = Depends(deps.get_db),
    order_in: PurchaseOrderCreate,
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN, UserRole.INVENTORY_MANAGER])),
):
    return await PurchaseController.create(db, order_in=order_in)

@router.put("/{order_id}/receive", response_model=PurchaseOrderResponse)
async def receive_purchase_order(
    *,
    db: AsyncSession = Depends(deps.get_db),
    order_id: int,
    receipt_in: PurchaseOrderReceipt,
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN, UserRole.INVENTORY_MANAGER])),
):
    order = await PurchaseController.receive(db, order_id=order_id, receipt_in=receipt_in, user_id=current_user.id)
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada o ya completada")
    return order

@router.delete("/{order_id}")
async def delete_purchase_order(
    *,
    db: AsyncSession = Depends(deps.get_db),
    order_id: int,
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    result = await PurchaseController.delete(db, order_id=order_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if result is False:
        raise HTTPException(
            status_code=400,
            detail="No se puede eliminar una orden que ya fue recibida",
        )
    return {"message": "Orden eliminada", "id": order_id}

from sqlalchemy import select
from app.models.purchase_item import PurchaseItem
from app.models.product import Product
from pydantic import BaseModel

class LinkProductIn(BaseModel):
    product_id: int

@router.put("/items/{item_id}/link")
async def link_purchase_item_to_product(
    item_id: int,
    link_in: LinkProductIn,
    db: AsyncSession = Depends(deps.get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN, UserRole.INVENTORY_MANAGER])),
):
    stmt = select(PurchaseItem).where(PurchaseItem.id == item_id)
    result = await db.execute(stmt)
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="Item de orden de compra no encontrado")
        
    prod_stmt = select(Product).where(Product.id == link_in.product_id)
    prod_result = await db.execute(prod_stmt)
    product = prod_result.scalar_one_or_none()
    if not product:
        raise HTTPException(status_code=404, detail="Producto no encontrado")
        
    item.product_id = product.id
    item.product_name = product.name
    item.cost_price = product.cost_price
    
    await db.commit()
    await db.refresh(item)
    return {"success": True, "item_id": item.id, "product_id": product.id}


@router.post("/auto-restock")
async def generate_auto_restock_orders(
    db: AsyncSession = Depends(deps.get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN, UserRole.INVENTORY_MANAGER])),
):
    """
    Reabastecimiento automático: detecta productos con stock <= stock mínimo,
    los agrupa por proveedor y crea Órdenes de Compra en estado Borrador (DRAFT).
    """
    from collections import defaultdict
    from app.models.purchase_order import PurchaseOrder, PurchaseStatus
    from app.services.audit_service import AuditService

    stmt = select(Product).where(Product.stock_quantity <= Product.min_stock_level)
    low_products = (await db.execute(stmt)).scalars().all()

    if not low_products:
        return {
            "created_orders_count": 0,
            "total_products_included": 0,
            "order_ids": [],
            "message": "No hay productos por debajo del stock mínimo.",
        }

    grouped = defaultdict(list)
    for p in low_products:
        grouped[p.provider_id].append(p)

    created_ids = []
    for provider_id, prods in grouped.items():
        note = (
            "Orden generada automáticamente por stock bajo"
            if provider_id is not None
            else "Orden automática por stock bajo (productos sin proveedor asignado)"
        )
        po = PurchaseOrder(
            provider_id=provider_id,
            status=PurchaseStatus.DRAFT,
            notes=note,
        )
        db.add(po)
        await db.flush()

        for p in prods:
            target_stock = max((p.min_stock_level or 5) * 2, 5)
            qty_needed = max(target_stock - int(p.stock_quantity or 0), 5)
            db.add(
                PurchaseItem(
                    purchase_id=po.id,
                    product_id=p.id,
                    product_name=p.name,
                    requested_quantity=qty_needed,
                    received_quantity=0,
                    cost_price=float(p.cost_price or 0.0),
                )
            )
        created_ids.append(po.id)

    await db.commit()
    await AuditService.log_action(
        db,
        user_id=current_user.id,
        action="AUTO_RESTOCK_ORDERS",
        table_name="purchase_orders",
        details=f"Generadas {len(created_ids)} orden(es) automáticas con {len(low_products)} producto(s) de stock bajo.",
    )
    return {
        "created_orders_count": len(created_ids),
        "total_products_included": len(low_products),
        "order_ids": created_ids,
        "message": f"Se generaron {len(created_ids)} orden(es) de compra en borrador.",
    }


