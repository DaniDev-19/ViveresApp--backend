from fastapi import APIRouter, UploadFile, File, HTTPException, Query, status, Depends
from app.services.image_service import image_service
from app.api import deps
from app.core.rate_limit import RateLimiter
from app.models.user import User, UserRole

router = APIRouter()
proof_rate_limiter = RateLimiter(max_requests=10, window_seconds=300, scope="payment_proof")


@router.post("/image", status_code=status.HTTP_201_CREATED)
async def upload_image(
    file: UploadFile = File(...),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN, UserRole.INVENTORY_MANAGER])),
):
    """
    Sube y optimiza una imagen de producto a formato WebP (máx. 5 MB).
    """
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El archivo debe ser una imagen válida.",
        )

    try:
        url = await image_service.save_image(file)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    return {"url": url}


@router.delete("/image")
async def delete_uploaded_image(
    url: str = Query(..., min_length=1),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN, UserRole.INVENTORY_MANAGER])),
):
    """Elimina una imagen subida previamente en static/uploads/ para evitar archivos huérfanos."""
    if not url.startswith("/static/uploads/") and not url.startswith("http"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Ruta de imagen no válida.")
    image_service.delete_image(url)
    return {"deleted": True}


@router.post(
    "/payment-proof",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(proof_rate_limiter)],
)
async def upload_payment_proof(file: UploadFile = File(...)):
    """
    Endpoint público protegido por rate-limit para subir comprobantes de pago
    desde el autopago web (máx. 5 MB, validación real de imagen).
    """
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El comprobante debe ser una imagen válida (JPG, PNG o WebP).",
        )

    try:
        url = await image_service.save_image(file, width=1000, prefix="proof_")
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    return {"url": url}


@router.delete("/image")
async def delete_uploaded_image(
    url: str = Query(..., min_length=1),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN, UserRole.INVENTORY_MANAGER])),
):
    """Elimina una imagen subida previamente en static/uploads/ para evitar archivos huérfanos."""
    if not url.startswith("/static/uploads/") and not url.startswith("http"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Ruta de imagen no válida.")
    image_service.delete_image(url)
    return {"deleted": True}

