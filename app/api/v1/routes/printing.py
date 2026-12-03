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


def _get_default_windows_printer() -> str:
    import ctypes
    from ctypes import wintypes

    winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)
    winspool.GetDefaultPrinterW.argtypes = [wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    winspool.GetDefaultPrinterW.restype = wintypes.BOOL

    size = wintypes.DWORD(0)
    winspool.GetDefaultPrinterW(None, ctypes.byref(size))
    if size.value == 0:
        raise RuntimeError("No hay ninguna impresora predeterminada configurada en Windows.")
    buf = ctypes.create_unicode_buffer(size.value)
    if not winspool.GetDefaultPrinterW(buf, ctypes.byref(size)):
        raise RuntimeError("No se pudo obtener la impresora predeterminada de Windows.")
    return buf.value


def _print_pdf_via_windows_gdi(pdf_path: str, printer_name: Optional[str] = None) -> None:
    import ctypes
    from ctypes import wintypes
    import pypdfium2 as pdfium
    from PIL import Image

    target_printer = (printer_name or "").strip() or _get_default_windows_printer()

    gdi32 = ctypes.WinDLL("gdi32.dll", use_last_error=True)

    class DOCINFOW(ctypes.Structure):
        _fields_ = [
            ("cbSize", ctypes.c_int),
            ("lpszDocName", wintypes.LPCWSTR),
            ("lpszOutput", wintypes.LPCWSTR),
            ("lpszDatatype", wintypes.LPCWSTR),
            ("fwType", wintypes.DWORD),
        ]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", ctypes.c_long),
            ("biHeight", ctypes.c_long),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", ctypes.c_long),
            ("biYPelsPerMeter", ctypes.c_long),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    gdi32.CreateDCW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p]
    gdi32.CreateDCW.restype = wintypes.HDC
    gdi32.GetDeviceCaps.argtypes = [wintypes.HDC, ctypes.c_int]
    gdi32.GetDeviceCaps.restype = ctypes.c_int
    gdi32.StartDocW.argtypes = [wintypes.HDC, ctypes.POINTER(DOCINFOW)]
    gdi32.StartDocW.restype = ctypes.c_int
    gdi32.StartPage.argtypes = [wintypes.HDC]
    gdi32.StartPage.restype = ctypes.c_int
    gdi32.StretchDIBits.argtypes = [
        wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ctypes.c_void_p, ctypes.POINTER(BITMAPINFOHEADER), wintypes.UINT, wintypes.DWORD,
    ]
    gdi32.StretchDIBits.restype = ctypes.c_int
    gdi32.EndPage.argtypes = [wintypes.HDC]
    gdi32.EndPage.restype = ctypes.c_int
    gdi32.EndDoc.argtypes = [wintypes.HDC]
    gdi32.EndDoc.restype = ctypes.c_int
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.DeleteDC.restype = wintypes.BOOL

    hdc = gdi32.CreateDCW("WINSPOOL", target_printer, None, None)
    if not hdc:
        raise RuntimeError(f"No se pudo abrir la impresora '{target_printer}'.")

    doc_started = False
    pdf = None
    try:
        HORZRES = 8
        VERTRES = 10
        LOGPIXELSX = 88
        DIB_RGB_COLORS = 0
        SRCCOPY = 0x00CC0020

        page_w = gdi32.GetDeviceCaps(hdc, HORZRES)
        page_h = gdi32.GetDeviceCaps(hdc, VERTRES)
        dpi_x = gdi32.GetDeviceCaps(hdc, LOGPIXELSX) or 203
        scale = max(min(dpi_x / 72.0, 4.0), 2.0)

        doc_info = DOCINFOW()
        doc_info.cbSize = ctypes.sizeof(DOCINFOW)
        doc_info.lpszDocName = "ViveresApp Ticket"
        doc_info.lpszOutput = None
        doc_info.lpszDatatype = None
        doc_info.fwType = 0

        if gdi32.StartDocW(hdc, ctypes.byref(doc_info)) <= 0:
            raise RuntimeError(f"No se pudo iniciar el trabajo de impresión en '{target_printer}'.")
        doc_started = True

        pdf = pdfium.PdfDocument(pdf_path)
        for page in pdf:
            bitmap = page.render(scale=scale)
            pil_img = bitmap.to_pil().convert("RGBA")
            img_w, img_h = pil_img.size

            # Escalar manteniendo proporción dentro del área imprimible
            ratio = min(page_w / img_w, page_h / img_h) if img_w > 0 and img_h > 0 else 1.0
            dest_w = max(1, int(img_w * ratio))
            dest_h = max(1, int(img_h * ratio))

            r, g, b, a = pil_img.split()
            bgra_bytes = Image.merge("RGBA", (b, g, r, a)).tobytes()

            bmi = BITMAPINFOHEADER()
            bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi.biWidth = img_w
            bmi.biHeight = -img_h  # Top-down DIB
            bmi.biPlanes = 1
            bmi.biBitCount = 32
            bmi.biCompression = 0  # BI_RGB
            bmi.biSizeImage = len(bgra_bytes)

            if gdi32.StartPage(hdc) <= 0:
                raise RuntimeError("Error al iniciar página en la impresora.")
            res_bits = gdi32.StretchDIBits(
                hdc,
                0, 0, dest_w, dest_h,
                0, 0, img_w, img_h,
                bgra_bytes, ctypes.byref(bmi), DIB_RGB_COLORS, SRCCOPY,
            )
            gdi32.EndPage(hdc)
            if res_bits <= 0:
                raise RuntimeError("Error al enviar imagen del documento a la impresora.")
    finally:
        if pdf is not None:
            pdf.close()
        if doc_started:
            gdi32.EndDoc(hdc)
        gdi32.DeleteDC(hdc)


def _send_pdf_to_windows_printer(pdf_path: str, printer_name: Optional[str] = None) -> None:
    try:
        _print_pdf_via_windows_gdi(pdf_path, printer_name)
        return
    except ImportError:
        pass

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
