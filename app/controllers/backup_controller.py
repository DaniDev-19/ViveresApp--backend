from datetime import datetime
from typing import List
from sqlalchemy.ext.asyncio import AsyncSession

from app.controllers.setting_controller import SettingController
from app.schemas.backup import BackupConfig, BackupFileInfo, BackupListResponse
from app.services.audit_service import AuditService
from app.services.backup_service import BackupService, find_pg_dump, format_bytes

BACKUP_CONFIG_KEY = "backup_config"


class BackupController:
    @staticmethod
    async def get_config(db: AsyncSession) -> BackupConfig:
        row = await SettingController.get(db, BACKUP_CONFIG_KEY)
        if row and isinstance(row.value, dict):
            return BackupConfig(**row.value)
        return BackupConfig()

    @staticmethod
    async def update_config(
        db: AsyncSession, payload: BackupConfig, user_id: int
    ) -> BackupConfig:
        await SettingController.update(db, BACKUP_CONFIG_KEY, payload.model_dump())
        await AuditService.log_action(
            db,
            user_id=user_id,
            action="UPDATE_BACKUP_CONFIG",
            table_name="settings",
            details=f"Auto-backup={'ON' if payload.enabled else 'OFF'} a las {payload.schedule_hour:02d}:{payload.schedule_minute:02d}, retención={payload.retention_count}",
        )
        return payload

    @staticmethod
    async def list_backups(db: AsyncSession) -> BackupListResponse:
        config = await BackupController.get_config(db)
        items = BackupService.list_backups()
        total_bytes = sum(i.size_bytes for i in items)
        return BackupListResponse(
            backups=items,
            total_count=len(items),
            total_size_bytes=total_bytes,
            total_size_formatted=format_bytes(total_bytes),
            config=config,
            pg_dump_available=find_pg_dump() is not None,
        )

    @staticmethod
    async def create_manual(
        db: AsyncSession, description: str, user_id: int
    ) -> BackupFileInfo:
        config = await BackupController.get_config(db)
        info = await BackupService.create_backup(
            backup_type="manual",
            description=description,
            retention_count=config.retention_count,
        )
        await AuditService.log_action(
            db,
            user_id=user_id,
            action="CREATE_BACKUP",
            table_name="backups",
            details=f"Respaldo manual creado: {info.filename} ({info.size_formatted})",
        )
        return info

    @staticmethod
    async def delete_bulk(
        db: AsyncSession, filenames: List[str], user_id: int
    ) -> dict:
        deleted, freed = BackupService.delete_files(filenames)
        if deleted > 0:
            await AuditService.log_action(
                db,
                user_id=user_id,
                action="DELETE_BACKUPS",
                table_name="backups",
                details=f"Eliminados {deleted} respaldo(s), liberados {format_bytes(freed)}",
            )
        return {
            "deleted_count": deleted,
            "freed_bytes": freed,
            "freed_formatted": format_bytes(freed),
        }

    @staticmethod
    async def cleanup_old(
        db: AsyncSession, keep_latest: int, user_id: int
    ) -> dict:
        deleted, freed = BackupService.cleanup_old(keep_latest)
        if deleted > 0:
            await AuditService.log_action(
                db,
                user_id=user_id,
                action="CLEANUP_BACKUPS",
                table_name="backups",
                details=f"Limpieza automática: eliminados {deleted} respaldo(s) antiguos (conservados {keep_latest}), liberados {format_bytes(freed)}",
            )
        return {
            "deleted_count": deleted,
            "freed_bytes": freed,
            "freed_formatted": format_bytes(freed),
        }

    @staticmethod
    async def run_scheduled_if_due(db: AsyncSession) -> bool:
        config = await BackupController.get_config(db)
        if not config.enabled:
            return False

        now = datetime.now()
        due_time = (now.hour, now.minute) >= (config.schedule_hour, config.schedule_minute)
        if not due_time:
            return False

        if BackupService.has_auto_backup_today():
            return False

        await BackupService.create_backup(
            backup_type="auto",
            description=f"auto_{config.schedule_hour:02d}{config.schedule_minute:02d}",
            retention_count=config.retention_count,
        )
        return True
