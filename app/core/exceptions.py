from fastapi import Request, status
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from sqlalchemy.exc import SQLAlchemyError
from app.core.config import settings
from app.core.logging_config import get_logger

logger = get_logger("exceptions")


def _get_cors_headers(request: Request) -> dict[str, str]:
    """
    Asegura que incluso las respuestas de error (500/400/422) incluyan cabeceras CORS
    cuando el Origin está permitido, evitando que el navegador enmascare errores del servidor
    como bloqueos CORS.
    """
    origin = request.headers.get("origin")
    if not origin:
        return {}

    allowed = [str(o).rstrip("/") for o in settings.BACKEND_CORS_ORIGINS]
    normalized_origin = origin.rstrip("/")
    if "*" in allowed or normalized_origin in allowed:
        return {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Credentials": "true",
            "Vary": "Origin",
        }
    return {}


async def global_exception_handler(request: Request, exc: Exception):
    """
    Manejador global para excepciones no controladas.
    Devuelve un error 500 genérico y registra el error real en el archivo de log.
    """
    logger.exception(f"Error no controlado en {request.method} {request.url.path}: {exc}")
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "detail": "Error interno del servidor. Por favor contacte al soporte."
        },
        headers=_get_cors_headers(request),
    )


async def sqlalchemy_exception_handler(request: Request, exc: SQLAlchemyError):
    """
    Manejador para errores de base de datos.
    """
    logger.error(f"Error de Base de Datos en {request.method} {request.url.path}: {exc}")
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "Error en la operación de base de datos."},
        headers=_get_cors_headers(request),
    )


async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """
    Manejador personalizado para errores de validación de Pydantic.
    Extrae mensajes personalizados de validadores y los retorna de manera amigable.
    """
    errors = exc.errors()
    cors_headers = _get_cors_headers(request)
    
    # Intentar extraer el primer mensaje de error personalizado
    if errors and len(errors) > 0:
        first_error = errors[0]
        
        # Caso especial: customer_id es null o falta
        if first_error.get('loc') == ('body', 'customer_id'):
            error_type = first_error.get('type', '')
            # Si el error es por campo faltante o null
            if error_type in ['missing', 'int_parsing', 'int_type']:
                return JSONResponse(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    content={"detail": "Debe seleccionar un cliente para realizar la venta"},
                    headers=cors_headers,
                )
        
        # Si el error tiene un mensaje personalizado (de un validador), usarlo
        if 'msg' in first_error:
            error_msg = first_error['msg']
            # Si es un ValueError de nuestro validador, extraer el mensaje
            if 'Value error,' in error_msg:
                error_msg = error_msg.replace('Value error, ', '')
            
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={"detail": error_msg},
                headers=cors_headers,
            )
    
    # Fallback al comportamiento por defecto
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={"detail": errors, "message": "Datos de entrada inválidos."},
        headers=cors_headers,
    )
