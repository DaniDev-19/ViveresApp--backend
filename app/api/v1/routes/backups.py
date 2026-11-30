from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import deps
from app.controllers.backup_controller import BackupController
from app.db.session import get_db
from app.models.user import User, UserRole
from app.schemas.backup import (
    BackupBulkDeleteRequest,
    BackupCleanupRequest,
    BackupConfig,
    BackupCreateRequest,
    BackupFileInfo,
    BackupListResponse,
)
from app.services.audit_service import AuditService
from app.services.backup_service import BackupService

router = APIRouter()


@router.get("/", response_model=BackupListResponse)
async def list_backups(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Lista los respaldos almacenados en backend/backups y su configuración (solo Admin)."""
    return await BackupController.list_backups(db)


@router.post("/create", response_model=BackupFileInfo)
async def create_backup(
    payload: BackupCreateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Genera un respaldo manual inmediato con fecha y descripción personalizada (solo Admin)."""
    try:
        return await BackupController.create_manual(
            db, description=payload.description, user_id=current_user.id
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.put("/config", response_model=BackupConfig)
async def update_backup_config(
    payload: BackupConfig,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Actualiza la programación automática diaria y retención de respaldos (solo Admin)."""
    return await BackupController.update_config(db, payload, user_id=current_user.id)


@router.get("/download/{filename}")
async def download_backup(
    filename: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Descarga un archivo de respaldo validando estrictamente la ruta (solo Admin)."""
    try:
        path = BackupService.get_safe_path(filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if not path.exists():
        raise HTTPException(status_code=404, detail="Archivo de respaldo no encontrado")

    await AuditService.log_action(
        db,
        user_id=current_user.id,
        action="DOWNLOAD_BACKUP",
        table_name="backups",
        details=f"Respaldo descargado: {filename}",
    )
    return FileResponse(
        path=str(path),
        filename=filename,
        media_type="application/octet-stream",
    )


@router.post("/bulk-delete")
async def bulk_delete_backups(
    payload: BackupBulkDeleteRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Elimina por lotes los archivos de respaldo seleccionados (solo Admin)."""
    return await BackupController.delete_bulk(
        db, filenames=payload.filenames, user_id=current_user.id
    )


@router.post("/cleanup")
async def cleanup_old_backups(
    payload: BackupCleanupRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN])),
):
    """Limpia respaldos antiguos conservando únicamente los N más recientes (solo Admin)."""
    return await BackupController.cleanup_old(
        db, keep_latest=payload.keep_latest, user_id=current_user.id
    )
