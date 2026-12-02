import asyncio
import contextlib
import os
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.exceptions import RequestValidationError
from sqlalchemy.exc import SQLAlchemyError
from app.core.config import settings
from app.core import exceptions
from app.core.logging_config import get_logger
from app.db.session import AsyncSessionLocal
from app.controllers.backup_controller import BackupController

from app.api.v1.api import api_router

logger = get_logger("main")

# Detectar si estamos en un entorno cloud (Vercel, Render, etc.)
IS_CLOUD = os.environ.get("VERCEL", False) or os.environ.get("RENDER", False)


async def _daily_backup_loop():
    """Verifica periódicamente si corresponde generar el respaldo automático diario (8:00 AM por defecto)."""
    await asyncio.sleep(15)  # Gracia inicial para no frenar el arranque
    while True:
        try:
            async with AsyncSessionLocal() as db:
                await BackupController.run_scheduled_if_due(db)
        except Exception as exc:
            logger.warning(f"[AutoBackup] Advertencia en ciclo automático: {exc}")
        await asyncio.sleep(900)  # Revisa cada 15 minutos sin cargar el event loop


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = None
    if not IS_CLOUD:
        task = asyncio.create_task(_daily_backup_loop())
    try:
        yield
    finally:
        if task:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


app = FastAPI(
    title=settings.PROJECT_NAME,
    openapi_url=f"{settings.API_V1_STR}/openapi.json",
    lifespan=lifespan,
)

# Set all CORS enabled origins
if settings.BACKEND_CORS_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[str(origin) for origin in settings.BACKEND_CORS_ORIGINS],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Total-Count", "Content-Disposition"],
    )

# Registrar Manejadores de Excepciones
app.add_exception_handler(Exception, exceptions.global_exception_handler)
app.add_exception_handler(SQLAlchemyError, exceptions.sqlalchemy_exception_handler)
app.add_exception_handler(
    RequestValidationError, exceptions.validation_exception_handler
)

# Solo montar archivos estáticos en entorno local (no en cloud)
if not IS_CLOUD:
    os.makedirs("static/uploads", exist_ok=True)
    app.mount("/static", StaticFiles(directory="static"), name="static")

app.include_router(api_router, prefix=settings.API_V1_STR)


@app.get("/")
def root():
    return {"message": "Welcome to ViveresApp API"}
