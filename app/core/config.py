import json
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
ENV_FILE_PATH = BACKEND_DIR / ".env"


def normalize_async_database_url(url: str) -> tuple[str, dict[str, Any]]:
    """
    Normalizes PostgreSQL URLs for SQLAlchemy + asyncpg and extracts SSL connect_args.
    Prevents TypeError from asyncpg when URLs include libpq params like sslmode or channel_binding.
    """
    if not url:
        return url, {}

    raw = url.strip()
    if raw.startswith("psql "):
        raw = raw[len("psql "):].strip()
    if (raw.startswith("'") and raw.endswith("'")) or (
        raw.startswith('"') and raw.endswith('"')
    ):
        raw = raw[1:-1].strip()
    if raw.startswith("postgres://"):
        raw = "postgresql+asyncpg://" + raw[len("postgres://"):]
    elif raw.startswith("postgresql://") and not raw.startswith("postgresql+"):
        raw = "postgresql+asyncpg://" + raw[len("postgresql://"):]

    parsed = urlparse(raw)
    query_params = dict(parse_qsl(parsed.query, keep_blank_values=True))

    sslmode = query_params.pop("sslmode", "").lower()
    ssl_param = query_params.pop("ssl", "").lower()
    query_params.pop("channel_binding", None)

    needs_ssl = (
        sslmode in {"require", "verify-ca", "verify-full"}
        or ssl_param in {"true", "1", "require", "verify-ca", "verify-full"}
        or "neon.tech" in (parsed.hostname or "")
    )
    if needs_ssl:
        query_params["ssl"] = "require"

    clean_query = urlencode(query_params)
    clean_url = urlunparse(parsed._replace(query=clean_query))
    connect_args: dict[str, Any] = {}
    return clean_url, connect_args


class Settings(BaseSettings):
    PROJECT_NAME: str = "ViveresApp"
    API_V1_STR: str = "/api/v1"
    DATABASE_URL: str = (
        "postgresql+asyncpg://postgres:postgres@localhost:5432/viveres_app"
    )

    # Security
    SECRET_KEY: str = "your-super-secret-key-here"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440  # 24 horas

    # CORS
    BACKEND_CORS_ORIGINS: list[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://192.168.31.170:3000",
    ]

    @field_validator("BACKEND_CORS_ORIGINS", mode="before")
    @classmethod
    def assemble_cors_origins(cls, v: Any) -> list[str]:
        if isinstance(v, str):
            raw = v.strip()
            if raw.startswith("["):
                parsed = json.loads(raw)
                return [str(origin).strip().rstrip("/") for origin in parsed if str(origin).strip()]
            return [origin.strip().rstrip("/") for origin in raw.split(",") if origin.strip()]
        if isinstance(v, list):
            return [str(origin).strip().rstrip("/") for origin in v if str(origin).strip()]
        return []

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def normalize_database_url(cls, v: Any) -> str:
        if isinstance(v, str):
            clean_url, _ = normalize_async_database_url(v)
            return clean_url
        return v

    # Business Information
    BUSINESS_NAME: str = "Víveres Valentina"
    BUSINESS_RIF: str = "J-00000000-0"
    BUSINESS_PHONE: str = "+58 000 0000000"
    BUSINESS_ADDRESS: str = "Dirección del Negocio"
    BUSINESS_EMAIL: str = "contacto@ejemplo.com"

    # Payment QR Information
    PAGO_MOVIL_BANCO: str = "0102"
    PAGO_MOVIL_TELEFONO: str = "+58 000 0000000"
    PAGO_MOVIL_RIF_CI: str = "V-00000000"
    PAGO_MOVIL_NOMBRE: str = "Víveres Valentina"
    PAYPAL_CORREO: str = "contacto@ejemplo.com"
    BINANCE_PAY_ID: str = "000000000"
    ZINLI_CORREO: str = "contacto@ejemplo.com"
    AIRTM_CORREO: str = "contacto@ejemplo.com"

    # Storage Settings
    STORAGE_MODE: str = "local"  # "local" or "r2"
    R2_BUCKET: Optional[str] = None
    R2_ACCESS_KEY: Optional[str] = None
    R2_SECRET_KEY: Optional[str] = None
    R2_ENDPOINT: Optional[str] = None
    R2_PUBLIC_URL: Optional[str] = None
    # SMTP Settings
    SMTP_HOST: str = "smtp.gmail.com"

    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM: str = "ViveresApp <noreply@viveresapp.com>"

    model_config = SettingsConfigDict(
        case_sensitive=True,
        env_file=str(ENV_FILE_PATH),
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
Settings.model_rebuild()
