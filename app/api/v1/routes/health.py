import shutil
from pathlib import Path
from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.services.backup_service import BACKUP_DIR, find_pg_dump

router = APIRouter()


@router.get("/")
async def health_check(
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """
    Endpoint de monitoreo del sistema: verifica conectividad a PostgreSQL,
    disponibilidad de pg_dump y espacio libre en disco.
    """
    db_status = "ok"
    try:
        await db.execute(text("SELECT 1"))
    except Exception:
        db_status = "error"
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    pg_dump_ok = find_pg_dump() is not None
    disk_path = BACKUP_DIR if BACKUP_DIR.exists() else Path(__file__).resolve().parents[3]
    usage = shutil.disk_usage(disk_path)
    disk_free_gb = round(usage.free / (1024 ** 3), 2)

    overall = "healthy" if db_status == "ok" else "degraded"
    return {
        "status": overall,
        "database": db_status,
        "pg_dump_available": pg_dump_ok,
        "disk_free_gb": disk_free_gb,
    }
