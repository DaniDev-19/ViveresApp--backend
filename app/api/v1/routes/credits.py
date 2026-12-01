from typing import Optional
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import deps
from app.controllers.credit_controller import CreditController
from app.models.user import User, UserRole
from app.schemas.credit import CreditAccountResponse, CreditListResponse, CreditPaymentCreate

router = APIRouter()


@router.get("/", response_model=CreditListResponse)
async def list_credits(
    status_filter: Optional[str] = None,
    search: Optional[str] = None,
    skip: int = 0,
    limit: int = 100,
    db: AsyncSession = Depends(deps.get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN, UserRole.WORKER])),
):
    """Lista cuentas por cobrar (fiados/apartados) con filtros de estado y búsqueda."""
    return await CreditController.get_multi(
        db, status_filter=status_filter, search=search, skip=skip, limit=limit
    )


@router.post("/{credit_id}/payments", response_model=CreditAccountResponse)
async def register_credit_payment(
    credit_id: int,
    payload: CreditPaymentCreate,
    db: AsyncSession = Depends(deps.get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN, UserRole.WORKER])),
):
    """Registra un abono parcial o total a una cuenta por cobrar."""
    try:
        return await CreditController.register_payment(
            db, credit_id=credit_id, payload=payload, user_id=current_user.id
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
