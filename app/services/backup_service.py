import asyncio
import glob
import os
import re
import shutil
import subprocess
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Tuple
from urllib.parse import unquote, urlparse

from app.core.config import settings
from app.schemas.backup import BackupFileInfo

# Carpeta privada de respaldos fuera de /static
BACKUP_DIR = Path(__file__).resolve().parents[2] / "backups"
BACKUP_FILENAME_RE = re.compile(r"^[a-zA-Z0-9_\-\.]+\.dump$")
PARSED_NAME_RE = re.compile(
    r"^backup_(\d{4}-\d{2}-\d{2})_(\d{2}-\d{2}-\d{2})_(auto|manual)_(.+)\.dump$"
)


def format_bytes(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    if size < 1024 * 1024 * 1024:
        return f"{size / (1024 * 1024):.2f} MB"
    return f"{size / (1024 * 1024 * 1024):.2f} GB"


def sanitize_description(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", normalized).strip("_").lower()
    return (cleaned[:40] if cleaned else "respaldo")


def find_pg_dump() -> Optional[str]:
    in_path = shutil.which("pg_dump")
    if in_path:
        return in_path

    # Auto-detectar en Windows (ej. PostgreSQL 17, 16, 15...)
    candidates = sorted(
        glob.glob(r"C:\Program Files\PostgreSQL\*\bin\pg_dump.exe"),
        reverse=True,
    )
    for c in candidates:
        if os.path.isfile(c):
            return c
    return None


def parse_database_url() -> dict:
    raw = settings.DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://")
    parsed = urlparse(raw)
    return {
        "host": parsed.hostname or "localhost",
        "port": str(parsed.port or 5432),
        "user": unquote(parsed.username or "postgres"),
        "password": unquote(parsed.password or ""),
        "dbname": parsed.path.lstrip("/") or "viveres_app",
    }


class BackupService:
    @staticmethod
    def ensure_dir() -> Path:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        return BACKUP_DIR

    @staticmethod
    def get_safe_path(filename: str) -> Path:
        BackupService.ensure_dir()
        if not BACKUP_FILENAME_RE.match(filename):
            raise ValueError("Nombre de archivo de respaldo inválido")
        target = (BACKUP_DIR / filename).resolve()
        if target.parent != BACKUP_DIR.resolve():
            raise ValueError("Acceso denegado fuera de la carpeta de respaldos")
        return target

    @staticmethod
    def list_backups() -> List[BackupFileInfo]:
        BackupService.ensure_dir()
        files = []
        for entry in BACKUP_DIR.iterdir():
            if not entry.is_file() or entry.suffix != ".dump":
                continue
            stat = entry.stat()
            match = PARSED_NAME_RE.match(entry.name)
            if match:
                date_part, time_part, btype, raw_desc = match.groups()
                iso_str = f"{date_part}T{time_part.replace('-', ':')}"
                desc = raw_desc.replace("_", " ").capitalize()
            else:
                btype = "manual"
                iso_str = datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds")
                desc = entry.stem

            files.append(
                BackupFileInfo(
                    filename=entry.name,
                    description=desc,
                    backup_type=btype,  # type: ignore[arg-type]
                    created_at=iso_str,
                    size_bytes=stat.st_size,
                    size_formatted=format_bytes(stat.st_size),
                )
            )
        files.sort(key=lambda x: x.created_at, reverse=True)
        return files

    @staticmethod
    def has_auto_backup_today() -> bool:
        today_prefix = f"backup_{datetime.now().strftime('%Y-%m-%d')}_"
        for item in BackupService.list_backups():
            if item.backup_type == "auto" and item.filename.startswith(today_prefix):
                return True
        return False

    @staticmethod
    async def create_backup(
        backup_type: str = "manual",
        description: str = "respaldo_manual",
        retention_count: int = 30,
    ) -> BackupFileInfo:
        pg_dump_bin = find_pg_dump()
        if not pg_dump_bin:
            raise RuntimeError(
                "No se encontró pg_dump en el sistema. Verifica la instalación de PostgreSQL."
            )

        BackupService.ensure_dir()
        db_cfg = parse_database_url()
        now = datetime.now()
        stamp = now.strftime("%Y-%m-%d_%H-%M-%S")
        safe_desc = sanitize_description(description)
        btype = "auto" if backup_type == "auto" else "manual"

        final_name = f"backup_{stamp}_{btype}_{safe_desc}.dump"
        final_path = BACKUP_DIR / final_name
        temp_path = BACKUP_DIR / f".tmp_{final_name}"

        env = os.environ.copy()
        if db_cfg["password"]:
            env["PGPASSWORD"] = db_cfg["password"]

        cmd = [
            pg_dump_bin,
            "-h", db_cfg["host"],
            "-p", db_cfg["port"],
            "-U", db_cfg["user"],
            "-F", "c",
            "-Z", "6",
            "-f", str(temp_path),
            db_cfg["dbname"],
        ]

        # Usar asyncio.to_thread(subprocess.run) evita NotImplementedError en SelectorEventLoop de Windows (uvicorn --reload)
        result = await asyncio.to_thread(
            subprocess.run,
            cmd,
            env=env,
            capture_output=True,
        )

        if result.returncode != 0:
            if temp_path.exists():
                temp_path.unlink(missing_ok=True)
            err_msg = result.stderr.decode("utf-8", errors="ignore").strip() or "Error ejecutando pg_dump"
            raise RuntimeError(err_msg)

        os.replace(temp_path, final_path)
        BackupService.enforce_retention(retention_count)

        stat = final_path.stat()
        return BackupFileInfo(
            filename=final_name,
            description=safe_desc.replace("_", " ").capitalize(),
            backup_type=btype,  # type: ignore[arg-type]
            created_at=now.isoformat(timespec="seconds"),
            size_bytes=stat.st_size,
            size_formatted=format_bytes(stat.st_size),
        )

    @staticmethod
    def enforce_retention(retention_count: int) -> int:
        if retention_count < 1:
            return 0
        backups = BackupService.list_backups()
        removed = 0
        for old in backups[retention_count:]:
            try:
                (BACKUP_DIR / old.filename).unlink(missing_ok=True)
                removed += 1
            except OSError:
                pass
        return removed

    @staticmethod
    def delete_files(filenames: List[str]) -> Tuple[int, int]:
        deleted = 0
        freed_bytes = 0
        for name in filenames:
            try:
                path = BackupService.get_safe_path(name)
                if path.exists():
                    freed_bytes += path.stat().st_size
                    path.unlink()
                    deleted += 1
            except (ValueError, OSError):
                continue
        return deleted, freed_bytes

    @staticmethod
    def cleanup_old(keep_latest: int = 5) -> Tuple[int, int]:
        backups = BackupService.list_backups()
        to_delete = [b.filename for b in backups[keep_latest:]]
        if not to_delete:
            return 0, 0
        return BackupService.delete_files(to_delete)
