from datetime import date
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import deps
from app.controllers.expense_controller import ExpenseController
from app.models.user import User, UserRole
from app.schemas.expense import ExpenseCreate, ExpenseResponse

router = APIRouter()


@router.get("/", response_model=List[ExpenseResponse])
async def list_expenses(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    category: Optional[str] = None,
    skip: int = 0,
    limit: int = 100,
    db: AsyncSession = Depends(deps.get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Lista gastos operativos con filtros de fecha y categoría (solo Admin)."""
    return await ExpenseController.get_multi(
        db, start_date=start_date, end_date=end_date, category=category, skip=skip, limit=limit
    )


@router.post("/", response_model=ExpenseResponse, status_code=status.HTTP_201_CREATED)
async def create_expense(
    payload: ExpenseCreate,
    db: AsyncSession = Depends(deps.get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Registra un nuevo gasto operativo (solo Admin)."""
    return await ExpenseController.create(db, payload, user_id=current_user.id)


@router.delete("/{expense_id}")
async def delete_expense(
    expense_id: int,
    db: AsyncSession = Depends(deps.get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Elimina un gasto operativo (solo Admin)."""
    ok = await ExpenseController.delete(db, expense_id, user_id=current_user.id)
    if not ok:
        raise HTTPException(status_code=404, detail="Gasto no encontrado")
    return {"message": "Gasto eliminado", "id": expense_id}
