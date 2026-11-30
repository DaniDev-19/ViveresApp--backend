import io
from datetime import date
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)


def _styles():
    base = getSampleStyleSheet()
    return {
        "brand": ParagraphStyle(
            "Brand",
            parent=base["Normal"],
            fontSize=9,
            textColor=colors.HexColor("#4F46E5"),
            fontName="Helvetica-Bold",
            spaceAfter=4,
        ),
        "title": ParagraphStyle(
            "DocTitle",
            parent=base["Heading1"],
            fontSize=20,
            leading=24,
            textColor=colors.HexColor("#0F172A"),
            fontName="Helvetica-Bold",
            spaceAfter=6,
        ),
        "subtitle": ParagraphStyle(
            "DocSubtitle",
            parent=base["Normal"],
            fontSize=10.5,
            leading=14,
            textColor=colors.HexColor("#475569"),
            spaceAfter=14,
        ),
        "h1": ParagraphStyle(
            "SecH1",
            parent=base["Heading2"],
            fontSize=13,
            leading=17,
            textColor=colors.HexColor("#1E1B4B"),
            fontName="Helvetica-Bold",
            spaceBefore=12,
            spaceAfter=6,
        ),
        "h2": ParagraphStyle(
            "SecH2",
            parent=base["Heading3"],
            fontSize=10.5,
            leading=14,
            textColor=colors.HexColor("#312E81"),
            fontName="Helvetica-Bold",
            spaceBefore=8,
            spaceAfter=4,
        ),
        "body": ParagraphStyle(
            "Body",
            parent=base["Normal"],
            fontSize=9.5,
            leading=13.5,
            textColor=colors.HexColor("#1E293B"),
            spaceAfter=5,
        ),
        "bullet": ParagraphStyle(
            "BulletItem",
            parent=base["Normal"],
            fontSize=9.5,
            leading=13.5,
            leftIndent=14,
            textColor=colors.HexColor("#1E293B"),
            spaceAfter=4,
        ),
        "code": ParagraphStyle(
            "CodeBlock",
            parent=base["Normal"],
            fontName="Courier",
            fontSize=8.3,
            leading=11.5,
            textColor=colors.HexColor("#0F172A"),
            backColor=colors.HexColor("#F1F5F9"),
            borderColor=colors.HexColor("#CBD5E1"),
            borderWidth=0.6,
            borderPadding=7,
            spaceBefore=4,
            spaceAfter=8,
        ),
        "callout": ParagraphStyle(
            "Callout",
            parent=base["Normal"],
            fontSize=9,
            leading=12.5,
            textColor=colors.HexColor("#1E293B"),
            backColor=colors.HexColor("#EEF2FF"),
            borderColor=colors.HexColor("#818CF8"),
            borderWidth=0.6,
            borderPadding=8,
            spaceBefore=6,
            spaceAfter=8,
        ),
    }


def _add_page_footer(canvas, doc, doc_label: str):
    canvas.saveState()
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(colors.HexColor("#64748B"))
    canvas.drawString(0.65 * inch, 0.45 * inch, f"{doc_label}  |  Generado: {date.today().strftime('%d/%m/%Y')}")
    canvas.drawRightString(letter[0] - 0.65 * inch, 0.45 * inch, f"Pagina {doc.page}")
    canvas.restoreState()


def _styled_table(rows, col_widths):
    t = Table(rows, colWidths=col_widths)
    t.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1E1B4B")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, 0), 9),
                ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
                ("FONTSIZE", (0, 1), (-1, -1), 8.5),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("LEFTPADDING", (0, 0), (-1, -1), 7),
                ("RIGHTPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    return t


class ManualPdfService:
    @staticmethod
    def generate_installation_manual_pdf(business_name: str, business_rif: str) -> bytes:
        s = _styles()
        buf = io.BytesIO()
        doc = SimpleDocTemplate(
            buf,
            pagesize=letter,
            topMargin=0.65 * inch,
            bottomMargin=0.7 * inch,
            leftMargin=0.65 * inch,
            rightMargin=0.65 * inch,
        )
        el = []

        # Portada / Encabezado
        el.append(Paragraph(f"{business_name.upper()}  |  RIF: {business_rif}", s["brand"]))
        el.append(Paragraph("MANUAL TECNICO DE INSTALACION Y DESPLIEGUE", s["title"]))
        el.append(
            Paragraph(
                "Guia paso a paso para la instalacion del servidor Backend (FastAPI + PostgreSQL 17), "
                "aplicacion Frontend (Next.js 16), restauracion de base de datos por terminal y pgAdmin 4, "
                "tunel cifrado Cloudflare y respaldo automatico diario.",
                s["subtitle"],
            )
        )

        # 1. Requisitos
        el.append(Paragraph("1. Requisitos Previos del Sistema", s["h1"]))
        el.append(
            _styled_table(
                [
                    ["Componente", "Version Recomendada", "Observacion"],
                    ["Sistema Operativo", "Windows 10 / 11 (64 bits)", "Permisos de administrador para servicios."],
                    ["Python", "3.12 o superior", "Marcar 'Add Python to PATH' al instalar."],
                    ["PostgreSQL + pgAdmin", "PostgreSQL 17", "Incluye pg_dump.exe, pg_restore.exe y pgAdmin 4."],
                    ["Node.js", "20 LTS o superior", "Necesario para compilar/ejecutar el Frontend."],
                    ["Cloudflared (Opcional)", "Ultima version Windows", "Para exponer backend local hacia Vercel por HTTPS."],
                ],
                [1.8 * inch, 1.8 * inch, 3.6 * inch],
            )
        )
        el.append(Spacer(1, 8))

        # 2. Instalacion del Backend
        el.append(Paragraph("2. Instalacion del Backend (Servidor API)", s["h1"]))
        el.append(Paragraph("<b>Paso 2.1: Copiar archivos y crear entorno virtual</b>", s["h2"]))
        el.append(
            Paragraph(
                "Copie la carpeta <b>backend/</b> al equipo destino (ej. C:\\ViveresApp\\backend) omitiendo las carpetas .venv y __pycache__. "
                "Abra PowerShell dentro de la carpeta backend y ejecute:",
                s["body"],
            )
        )
        el.append(
            Paragraph(
                "python -m venv .venv<br/>"
                ".\\.venv\\Scripts\\Activate.ps1<br/>"
                "pip install -r requirements.txt",
                s["code"],
            )
        )
        el.append(
            Paragraph(
                "Nota: Si PowerShell bloquea la ejecucion de scripts, ejecute una vez: "
                "Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser",
                s["callout"],
            )
        )

        el.append(Paragraph("<b>Paso 2.2: Configurar el archivo .env del Backend</b>", s["h2"]))
        el.append(
            Paragraph(
                "Duplique el archivo .env.example como <b>.env</b> dentro de backend/ y configure las credenciales tecnicas:",
                s["body"],
            )
        )
        el.append(
            Paragraph(
                "DATABASE_URL=postgresql+asyncpg://postgres:SU_CLAVE@localhost:5432/viveres_app<br/>"
                "SECRET_KEY=clave_secreta_larga_y_aleatoria<br/>"
                "BACKEND_CORS_ORIGINS=[\"https://su-tienda.vercel.app\",\"http://localhost:3000\"]<br/>"
                "STORAGE_MODE=local",
                s["code"],
            )
        )
        el.append(
            Paragraph(
                "Los datos comerciales (nombre, RIF, cuentas de pago, mapa y delivery) se gestionan desde la interfaz web (/settings) "
                "y quedan guardados en PostgreSQL, por lo que no requieren edicion manual en el .env.",
                s["body"],
            )
        )

        # 3. Base de datos: Terminal y pgAdmin 4
        el.append(PageBreak())
        el.append(Paragraph("3. Configuracion y Migracion de Base de Datos (PostgreSQL 17)", s["h1"]))

        el.append(Paragraph("3.1 Opcion A: Creacion inicial y respaldo por Terminal (CLI)", s["h2"]))
        el.append(Paragraph("Para una instalacion limpia desde cero, con el entorno .venv activado ejecute:", s["body"]))
        el.append(
            Paragraph(
                "python create_db.py<br/>"
                "alembic upgrade head",
                s["code"],
            )
        )
        el.append(Paragraph("Para generar un respaldo manual o restaurar un archivo .dump por terminal:", s["body"]))
        el.append(
            Paragraph(
                "# Generar respaldo (pg_dump):<br/>"
                "&amp; \"C:\\Program Files\\PostgreSQL\\17\\bin\\pg_dump.exe\" -h localhost -U postgres -F c -Z 6 -f respaldo.dump viveres_app<br/><br/>"
                "# Restaurar respaldo existente (pg_restore):<br/>"
                "&amp; \"C:\\Program Files\\PostgreSQL\\17\\bin\\pg_restore.exe\" -h localhost -U postgres -d viveres_app -c respaldo.dump",
                s["code"],
            )
        )

        el.append(Paragraph("3.2 Opcion B: Configuracion, Backup y Restore desde pgAdmin 4 (Interfaz Grafica)", s["h2"]))
        el.append(Paragraph("<b>Crear la base de datos en pgAdmin 4:</b>", s["body"]))
        el.append(Paragraph("1. Abra <b>pgAdmin 4</b> e ingrese la clave maestra de su servidor PostgreSQL 17.", s["bullet"]))
        el.append(Paragraph("2. En el panel izquierdo expanda <b>Servers &gt; PostgreSQL 17</b>.", s["bullet"]))
        el.append(Paragraph("3. Haga clic derecho sobre <b>Databases &gt; Create &gt; Database...</b>", s["bullet"]))
        el.append(Paragraph("4. En <b>Database</b> escriba <b>viveres_app</b>, seleccione Owner <b>postgres</b> y pulse <b>Save</b>.", s["bullet"]))

        el.append(Paragraph("<b>Generar un respaldo (Backup) desde pgAdmin 4:</b>", s["body"]))
        el.append(Paragraph("1. Clic derecho sobre la base de datos <b>viveres_app &gt; Backup...</b>", s["bullet"]))
        el.append(Paragraph("2. En <b>Filename</b> elija la ruta y nombre (ej. respaldo_manual.dump).", s["bullet"]))
        el.append(Paragraph("3. En <b>Format</b> seleccione <b>Custom</b>, Encoding <b>UTF8</b> y pulse <b>Backup</b>.", s["bullet"]))

        el.append(Paragraph("<b>Restaurar un respaldo (.dump) desde pgAdmin 4:</b>", s["body"]))
        el.append(Paragraph("1. Clic derecho sobre la base de datos <b>viveres_app &gt; Restore...</b>", s["bullet"]))
        el.append(Paragraph("2. En <b>Format</b> seleccione <b>Custom or tar</b>.", s["bullet"]))
        el.append(Paragraph("3. En <b>Filename</b> busque el archivo .dump generado por el sistema (carpeta backend/backups/).", s["bullet"]))
        el.append(Paragraph("4. En la pestana <b>Data Options / Options</b> active <b>Clean before restore</b> si desea reemplazar datos previos y pulse <b>Restore</b>.", s["bullet"]))

        # 4. Ejecucion del Backend y Tunel Cloudflare
        el.append(Paragraph("4. Ejecucion del Servidor Backend y Conexion Segura (Cloudflare Tunnel)", s["h1"]))
        el.append(Paragraph("Para iniciar el servidor API localmente:", s["body"]))
        el.append(Paragraph("uvicorn app.main:app --host 0.0.0.0 --port 8000", s["code"]))
        el.append(
            Paragraph(
                "Para que inicie automaticamente al encender la computadora Windows, cree un archivo iniciar_backend.bat "
                "con la activacion de .venv y el comando uvicorn, y coloque un acceso directo en la carpeta shell:startup.",
                s["body"],
            )
        )
        el.append(Paragraph("<b>Exponer el Backend local a la nube con Cloudflare Tunnel:</b>", s["h2"]))
        el.append(Paragraph("1. Cree un tunel en Cloudflare Zero Trust apuntando el subdominio (ej. api.sudominio.com) hacia <b>http://localhost:8000</b>.", s["bullet"]))
        el.append(Paragraph("2. Abra PowerShell como Administrador e instale el conector permanente como servicio de Windows:", s["bullet"]))
        el.append(Paragraph("cloudflared.exe service install &lt;TOKEN_DEL_TUNNEL&gt;", s["code"]))
        el.append(Paragraph("De esta forma el tunel se reconectara automaticamente tras reinicios o cortes de energia.", s["body"]))

        # 5. Instalacion del Frontend
        el.append(PageBreak())
        el.append(Paragraph("5. Instalacion y Despliegue del Frontend (Next.js 16)", s["h1"]))
        el.append(Paragraph("<b>Paso 5.1: Configurar variable de entorno</b>", s["h2"]))
        el.append(Paragraph("Dentro de la carpeta <b>frontend/</b> cree el archivo <b>.env.local</b> (o configure en Vercel):", s["body"]))
        el.append(
            Paragraph(
                "NEXT_PUBLIC_API_URL=https://api.sudominio.com/api/v1<br/>"
                "# En entorno local sin tunel use: http://localhost:8000/api/v1",
                s["code"],
            )
        )

        el.append(Paragraph("<b>Paso 5.2: Instalar dependencias y compilar para produccion</b>", s["h2"]))
        el.append(
            Paragraph(
                "cd frontend<br/>"
                "npm install<br/>"
                "npm run build<br/>"
                "npm run start",
                s["code"],
            )
        )
        el.append(
            Paragraph(
                "Despliegue en la nube (Vercel): Conecte el repositorio seleccionando la carpeta raiz <b>frontend</b>, "
                "defina la variable <b>NEXT_PUBLIC_API_URL</b> apuntando al subdominio de su Cloudflare Tunnel y despliegue.",
                s["callout"],
            )
        )

        # 6. Respaldos Automaticos
        el.append(Paragraph("6. Respaldos Automaticos Diarios (8:00 AM)", s["h1"]))
        el.append(
            Paragraph(
                "El Backend incluye un programador automatico en segundo plano que ejecuta pg_dump.exe todos los dias a las 08:00 AM "
                "(o al encender el equipo si estuvo apagado a esa hora). Los archivos comprimidos se almacenan de forma privada en "
                "<b>backend/backups/</b> con fecha, hora y descripcion. Desde <b>Configuracion &gt; Respaldos Automaticos</b> el "
                "administrador puede crear copias manuales, descargar archivos .dump, eliminar por lotes y limpiar respaldos antiguos.",
                s["body"],
            )
        )

        doc.build(
            el,
            onFirstPage=lambda c, d: _add_page_footer(c, d, f"{business_name} - Manual Tecnico de Instalacion"),
            onLaterPages=lambda c, d: _add_page_footer(c, d, f"{business_name} - Manual Tecnico de Instalacion"),
        )
        return buf.getvalue()

    @staticmethod
    def generate_user_manual_pdf(business_name: str, business_rif: str) -> bytes:
        s = _styles()
        buf = io.BytesIO()
        doc = SimpleDocTemplate(
            buf,
            pagesize=letter,
            topMargin=0.65 * inch,
            bottomMargin=0.7 * inch,
            leftMargin=0.65 * inch,
            rightMargin=0.65 * inch,
        )
        el = []

        # Portada
        el.append(Paragraph(f"{business_name.upper()}  |  RIF: {business_rif}", s["brand"]))
        el.append(Paragraph("MANUAL DE USUARIO FINAL", s["title"]))
        el.append(
            Paragraph(
                "Guia operativa completa para administradores, cajeros, encargados de inventario y repartidores. "
                "Describe el uso diario de cada modulo desde computadora o telefono movil.",
                s["subtitle"],
            )
        )

        # 1. Acceso y PWA
        el.append(Paragraph("1. Acceso al Sistema y Aplicacion Movil (PWA)", s["h1"]))
        el.append(Paragraph("- Ingrese con su nombre de usuario y contrasena asignados por el Administrador.", s["bullet"]))
        el.append(Paragraph("- En telefono o tablet puede instalar el sistema como App desde el banner inferior o menu del navegador ('Agregar a pantalla de inicio'). Al abrirla como App iniciara directamente en la pantalla de Login.", s["bullet"]))
        el.append(Paragraph("- En telefonos dispondra de una barra inferior fija con los accesos principales de su rol y un boton 'Mas' para ver el menu completo.", s["bullet"]))

        # 2. Punto de Venta (POS)
        el.append(Paragraph("2. Punto de Venta (POS) y Escaneo por Camara", s["h1"]))
        el.append(Paragraph("1. <b>Buscar o Escanear:</b> Use lector de codigo de barras USB, escriba el nombre/codigo o pulse el icono de <b>Camara</b> para escanear directamente con la camara del telefono.", s["bullet"]))
        el.append(Paragraph("2. <b>Control de Carrito:</b> Agregue productos con clic o boton (+), reste/elimine unidades con (-) y alterne entre precio normal u oferta (etiqueta naranja).", s["bullet"]))
        el.append(Paragraph("3. <b>Moneda de Referencia:</b> Cambie la vista entre USD, BCV o Paralelo (USDT). El sistema soporta pagos combinados (Efectivo Bs/USD, Pago Movil, Punto, Zelle, Binance, etc.).", s["bullet"]))
        el.append(Paragraph("4. <b>Comprobantes en Bolivares:</b> Al finalizar se genera el ticket en Bolivares (Bs.) listo para impresora termica 58mm/80mm, envio por WhatsApp, correo electronico o descarga en PDF.", s["bullet"]))

        # 3. Ventas, Devoluciones, Cambios y Facturero
        el.append(Paragraph("3. Historial de Ventas, Devoluciones, Cambios y Facturero", s["h1"]))
        el.append(Paragraph("- <b>Devoluciones:</b> Desde el historial de ventas seleccione la venta y pulse Devolucion para reingresar mercancia al stock y emitir nota de credito en Bolivares.", s["bullet"]))
        el.append(Paragraph("- <b>Cambios:</b> Permita intercambiar productos devueltos por nuevos articulos calculando automaticamente la diferencia.", s["bullet"]))
        el.append(Paragraph("- <b>Facturero Personalizado:</b> Disene facturas formales con marca de agua, importe ventas previas con 1 clic y descargue el documento en Bolivares (Bs.).", s["bullet"]))

        # 4. Inventario y Compras
        el.append(PageBreak())
        el.append(Paragraph("4. Inventario, Kardex y Compras a Proveedores", s["h1"]))
        el.append(Paragraph("- <b>Productos:</b> Cree o edite articulos definiendo costo, margen de ganancia, IVA, stock minimo y codigo de barras (con soporte de escaneo por camara movil).", s["bullet"]))
        el.append(Paragraph("- <b>Kardex de Movimientos:</b> Audite cada entrada, salida, ajuste manual, venta, devolucion o cambio registrado en el inventario.", s["bullet"]))
        el.append(Paragraph("- <b>Compras:</b> Genere ordenes de compra a sus proveedores y confirme la recepcion de mercancia para incrementar el stock automaticamente.", s["bullet"]))

        # 5. Clientes, Campanas, Tienda Web y Delivery
        el.append(Paragraph("5. Clientes, Campanas, Tienda Web y Delivery", s["h1"]))
        el.append(Paragraph("- <b>Clientes y Campanas:</b> Administre su cartera de clientes y envie mensajes promocionales por WhatsApp o correo electronico.", s["bullet"]))
        el.append(Paragraph("- <b>Tienda Web Publica:</b> Sus clientes pueden consultar el catalogo en linea, seleccionar retiro en tienda o delivery, ver sus cuentas bancarias con boton de copiado rapido y ubicar su local en Google Maps.", s["bullet"]))
        el.append(Paragraph("- <b>Pedidos Web y Delivery:</b> Verifique comprobantes de pago subidos por el cliente, apruebe pedidos y asigne entregas a sus repartidores.", s["bullet"]))

        # 6. Reportes y Estados Financieros
        el.append(Paragraph("6. Reportes Administrativos y Estados Financieros", s["h1"]))
        el.append(Paragraph("Desde el modulo <b>Reportes</b> (solo Administrador) podra descargar en PDF y Excel:", s["body"]))
        el.append(Paragraph("- <b>Reportes Operativos:</b> Ventas detalladas, Cierre de Caja Diario, Inventario valorizado, Rankings de productos, Devoluciones y Pedidos Web.", s["bullet"]))
        el.append(Paragraph("- <b>Estado de Resultados (Ganancias y Perdidas):</b> Muestra ventas netas, costo de la mercancia vendida y ganancia operativa real.", s["bullet"]))
        el.append(Paragraph("- <b>Balance General Simplificado:</b> Resume activos (caja + inventario al costo), pasivos (cuentas por pagar + IVA) y patrimonio neto.", s["bullet"]))
        el.append(Paragraph("- <b>Flujo de Efectivo:</b> Detalla entradas por cada metodo de pago frente a salidas por compras y reembolsos.", s["bullet"]))

        # 7. Configuracion y Respaldos
        el.append(Paragraph("7. Configuracion del Negocio y Respaldos Automaticos", s["h1"]))
        el.append(Paragraph("- <b>Datos del Negocio y Pagos:</b> Actualice nombre, RIF, telefono, direccion, mapa de Google Maps, Pago Movil, Zelle, Binance, Zinli, PayPal, AirTM y tarifas de delivery desde <b>Configuracion</b>.", s["bullet"]))
        el.append(Paragraph("- <b>Fichas QR Imprimibles:</b> Descargue afiches en PDF con codigos QR para colocar en caja (Pago Movil y Billeteras Digitales).", s["bullet"]))
        el.append(Paragraph("- <b>Respaldos Automaticos:</b> El sistema respalda la base de datos diariamente a las 8:00 AM. En Configuracion puede crear copias manuales con descripcion, descargarlas o limpiar respaldos antiguos.", s["bullet"]))

        # 8. Roles
        el.append(Paragraph("8. Roles de Usuario y Permisos", s["h1"]))
        el.append(
            _styled_table(
                [
                    ["Rol", "Modulos Habilitados"],
                    ["Administrador", "Acceso total: Dashboard, POS, Ventas, Inventario, Compras, Clientes, Reportes, Configuracion y Respaldos."],
                    ["Cajero (Worker)", "POS, Ventas, Clientes, Campanas, consulta de Inventario, Delivery y Facturero."],
                    ["Gerente de Inventario", "Inventario, Kardex de movimientos, Compras y Proveedores."],
                    ["Repartidor (Delivery)", "Pedidos Web y gestion de rutas y entregas en Delivery."],
                ],
                [1.8 * inch, 5.4 * inch],
            )
        )

        doc.build(
            el,
            onFirstPage=lambda c, d: _add_page_footer(c, d, f"{business_name} - Manual de Usuario"),
            onLaterPages=lambda c, d: _add_page_footer(c, d, f"{business_name} - Manual de Usuario"),
        )
        return buf.getvalue()
