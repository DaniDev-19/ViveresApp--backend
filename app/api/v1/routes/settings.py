from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.session import get_db
from app.controllers.setting_controller import SettingController
from app.schemas.settings import (
    SettingResponse,
    SettingBase,
    PublicConfigResponse,
    BusinessConfigUpdate,
)
from app.api import deps
from app.models.user import User, UserRole
from typing import List

router = APIRouter()

ALLOWED_SETTING_KEYS = {
    "business_info",
    "payment_methods",
    "delivery_fees",
    "return_exchange_days_limit",
}


@router.get("/public/config", response_model=PublicConfigResponse)
async def get_public_config(
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """
    Endpoint público de solo lectura con información del negocio,
    métodos de pago para autopago y tarifas de delivery.
    Nunca expone credenciales ni secretos del servidor.
    """
    response.headers["Cache-Control"] = "no-store, max-age=0"
    return await SettingController.get_resolved_config(db)


@router.put("/business-config", response_model=PublicConfigResponse)
async def update_business_config(
    payload: BusinessConfigUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Actualiza la configuración persistente del negocio (solo Administrador)."""
    return await SettingController.update_business_config(db, payload)


@router.get("/", response_model=List[SettingResponse])
async def get_settings(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_active_user),
):
    return await SettingController.get_all(db)


@router.get("/{key}", response_model=SettingResponse)
async def get_setting(
    key: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_active_user),
):
    setting = await SettingController.get(db, key)
    if not setting:
        raise HTTPException(status_code=404, detail="Setting not found")
    return setting


@router.post("/{key}", response_model=SettingResponse)
async def update_setting(
    key: str,
    setting_in: SettingBase,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    if key not in ALLOWED_SETTING_KEYS:
        raise HTTPException(status_code=400, detail="Clave de configuración no permitida")
    return await SettingController.update(db, key, setting_in.value)
