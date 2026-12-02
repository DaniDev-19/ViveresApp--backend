import asyncio
import os
import subprocess
import sys
import tempfile
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from app.api import deps
from app.models.user import User, UserRole

router = APIRouter()


def _send_pdf_to_windows_printer(pdf_path: str, printer_name: Optional[str] = None) -> None:
    if printer_name and printer_name.strip():
        safe_printer = printer_name.strip().replace('"', "")
        ps_cmd = (
            f'Start-Process -FilePath "{pdf_path}" -Verb PrintTo '
            f'-ArgumentList \'"{safe_printer}"\' -WindowStyle Hidden'
        )
    else:
        ps_cmd = f'Start-Process -FilePath "{pdf_path}" -Verb Print -WindowStyle Hidden'

    res = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps_cmd],
        capture_output=True,
        text=True,
        timeout=20,
    )
    if res.returncode != 0:
        err = (res.stderr or res.stdout or "Error al invocar cola de impresión en Windows").strip()
        raise RuntimeError(err)


def _send_pdf_to_unix_printer(pdf_path: str, printer_name: Optional[str] = None) -> None:
    cmd = ["lp"]
    if printer_name and printer_name.strip():
        cmd.extend(["-d", printer_name.strip()])
    cmd.append(pdf_path)
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    if res.returncode != 0:
        raise RuntimeError((res.stderr or "Error al imprimir con lp").strip())


@router.get("/printers", response_model=List[str])
async def list_server_printers(
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN, UserRole.WORKER])),
):
    """Lista las impresoras instaladas en el PC servidor."""
    if sys.platform != "win32":
        return []
    try:
        res = await asyncio.to_thread(
            subprocess.run,
            ["powershell", "-NoProfile", "-Command", "Get-Printer | Select-Object -ExpandProperty Name"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if res.returncode == 0 and res.stdout:
            return [line.strip() for line in res.stdout.splitlines() if line.strip()]
    except Exception:
        pass
    return []


@router.post("/server-print")
async def print_pdf_on_server(
    file: UploadFile = File(...),
    printer_name: Optional[str] = Form(None),
    current_user: User = Depends(deps.verify_roles([UserRole.ADMIN, UserRole.WORKER])),
):
    """
    Recibe un ticket/documento PDF desde cualquier dispositivo (teléfono/laptop por WiFi)
    y lo envía directamente a la cola de impresión del PC servidor.
    """
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Archivo PDF vacío.")
    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="El archivo supera el límite de 10 MB.")

    tmp_file = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
    tmp_path = tmp_file.name
    try:
        tmp_file.write(content)
        tmp_file.close()

        if sys.platform == "win32":
            await asyncio.to_thread(_send_pdf_to_windows_printer, tmp_path, printer_name)
        else:
            await asyncio.to_thread(_send_pdf_to_unix_printer, tmp_path, printer_name)
    except Exception as exc:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise HTTPException(
            status_code=400,
            detail=f"No se pudo enviar a la impresora del servidor: {exc}. Verifica que el servidor tenga impresora predeterminada y lector PDF instalado.",
        )

    async def _cleanup_later(path: str):
        await asyncio.sleep(30)
        try:
            if os.path.exists(path):
                os.unlink(path)
        except OSError:
            pass

    asyncio.create_task(_cleanup_later(tmp_path))
    return {"success": True, "message": "Enviado a la impresora del servidor."}
