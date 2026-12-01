from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import deps
from app.controllers.cash_session_controller import CashSessionController
from app.models.user import User, UserRole
from app.schemas.cash_session import (
    CashMovementCreate,
    CashSessionClose,
    CashSessionOpen,
    CashSessionSummary,
)

router = APIRouter()


@router.get("/active", response_model=Optional[CashSessionSummary])
async def get_active_cash_session(
    db: AsyncSession = Depends(deps.get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN, UserRole.WORKER])),
):
    """Obtiene el resumen de la caja abierta actual del usuario (o null si no hay)."""
    session = await CashSessionController.get_open_session(db, current_user.id)
    if not session:
        return None
    return await CashSessionController.build_summary(db, session.id)


@router.post("/open", response_model=CashSessionSummary)
async def open_cash_session(
    payload: CashSessionOpen,
    db: AsyncSession = Depends(deps.get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN, UserRole.WORKER])),
):
    """Abre un nuevo turno de caja con el fondo inicial en USD y Bs."""
    try:
        return await CashSessionController.open_session(db, current_user.id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/{session_id}/movements", response_model=CashSessionSummary)
async def add_cash_movement(
    session_id: int,
    payload: CashMovementCreate,
    db: AsyncSession = Depends(deps.get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN, UserRole.WORKER])),
):
    """Registra una entrada o salida de efectivo en gaveta durante el turno."""
    try:
        return await CashSessionController.add_movement(db, session_id, current_user.id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/{session_id}/close", response_model=CashSessionSummary)
async def close_cash_session(
    session_id: int,
    payload: CashSessionClose,
    db: AsyncSession = Depends(deps.get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN, UserRole.WORKER])),
):
    """Cierra la caja del turno calculando arqueo y diferencias (sobrante/faltante)."""
    try:
        return await CashSessionController.close_session(db, session_id, current_user.id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/history", response_model=List[CashSessionSummary])
async def get_cash_session_history(
    limit: int = 30,
    db: AsyncSession = Depends(deps.get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Historial de aperturas y cierres de caja (solo Admin)."""
    return await CashSessionController.list_history(db, limit=limit)
