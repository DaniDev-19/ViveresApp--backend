from typing import List, Literal
from pydantic import BaseModel, Field


class BackupConfig(BaseModel):
    enabled: bool = True
    schedule_hour: int = Field(default=8, ge=0, le=23)
    schedule_minute: int = Field(default=0, ge=0, le=59)
    retention_count: int = Field(default=30, ge=1, le=365)


class BackupCreateRequest(BaseModel):
    description: str = Field(default="respaldo_manual", max_length=60)


class BackupBulkDeleteRequest(BaseModel):
    filenames: List[str] = Field(..., min_length=1)


class BackupCleanupRequest(BaseModel):
    keep_latest: int = Field(default=5, ge=1, le=100)


class BackupFileInfo(BaseModel):
    filename: str
    description: str
    backup_type: Literal["auto", "manual"]
    created_at: str
    size_bytes: int
    size_formatted: str


class BackupListResponse(BaseModel):
    backups: List[BackupFileInfo]
    total_count: int
    total_size_bytes: int
    total_size_formatted: str
    config: BackupConfig
    pg_dump_available: bool
