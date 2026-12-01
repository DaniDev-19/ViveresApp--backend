# 🛒 Viveres App - Backend API (Pos & Inventory System)

Este es el núcleo de procesamiento de **Viveres App**, un sistema robusto de Punto de Venta (POS), Gestión de Inventario y Pedidos Públicos diseñado para alta eficiencia y escalabilidad.

Desarrollado y Arquitectado por: **DaniDev - Software Engineer**

---

## 🛠️ Stack Tecnológico

La arquitectura está basada en el concepto de **Async Fast-API Architecture**, priorizando el rendimiento no bloqueante y la integridad de datos.

- **Framework:** [FastAPI](https://fastapi.tiangolo.com/) (Python 3.12+)
- **Base de Datos:** PostgreSQL
- **ORM:** [SQLAlchemy 2.0](https://www.sqlalchemy.org/) (Async Engine)
- **Migraciones:** Alembic
- **Validación de Datos:** Pydantic V2
- **Almacenamiento:** Cloudflare R2 (S3 API) + Local Storage (Patrón Strategy)
- **Reportes:** ReportLab (PDF) & OpenPyxl (Excel)
- **Seguridad:** JWT (JSON Web Tokens) & Passlib (Bcrypt)

---

## 🏗️ Estructura de Carpetas

El proyecto sigue el patrón de diseño **Layered Architecture** (Arquitectura por Capas) para separar responsabilidades.

```text
backend/
├── app/
│   ├── api/                # Capa de Controladores (Endpoints)
│   │   └── v1/             # Versión 1 de la API
│   ├── core/               # Configuraciones Globales (JWT, Seguridad, Constantes)
│   ├── db/                 # Sesión de BD y Clase Base
│   ├── database/           # Scripts SQL Maestros y Migraciones
│   ├── models/             # Modelos de SQLAlchemy (Tablas)
│   ├── schemas/            # Pydantic Models (Input/Output Validation)
│   ├── services/           # Lógica de Negocio (Generación de reportes, cálculos complejos)
│   └── main.py             # Punto de entrada de la aplicación
├── alembic/                # Historial de migraciones de base de datos
├── requirements.txt        # Dependencias del sistema
└── .env                    # Variables de entorno (No incluido por seguridad)
```

---

## 🔒 Implementación de Seguridad

La seguridad es el pilar de **Viveres App**. Hemos implementado estándares de nivel industrial:

1. **Autenticación JWT:** Utiliza tokens firmados con algoritmos asimétricos para validar sesiones. Los tokens tienen un tiempo de expiración (TTL) controlado.
2. **Hashing de Contraseñas:** Ninguna contraseña se guarda en texto plano. Usamos **Bcrypt** con un factor de trabajo alto para prevenir ataques de fuerza bruta.
3. **CORS (Cross-Origin Resource Sharing):** Configurado estrictamente para permitir solo el dominio autorizado del frontend.
4. **Validación de Tipos (Sanitización):** Gracias a Pydantic, todos los inputs son validados y sanitizados antes de llegar a la lógica de negocio, previniendo inyecciones y datos malformados.
5. **SQL Injection Prevention:** SQLAlchemy utiliza consultas parametrizadas por defecto, eliminando el riesgo de inyecciones SQL.
6. **Rate Limiting y Protección de Subidas:** Limitación por ventana deslizante (`app/core/rate_limit.py`, compatible con `CF-Connecting-IP` de Cloudflare) en `/auth/login/access-token`, `/web-orders/` y `/uploads/payment-proof`. Las imágenes se validan por tamaño máximo (5 MB) y firma binaria real con Pillow.
7. **Integridad Transaccional y Precios:** `SaleController` bloquea filas con `.with_for_update()` y valida los precios enviados contra el catálogo oficial en servidor.
8. **Observabilidad y Salud (`/api/v1/health`):** Logging rotativo en `backend/logs/app.log` (`RotatingFileHandler`, 5 MB × 5) y endpoint `/api/v1/health` para verificar PostgreSQL, `pg_dump` y espacio en disco.

---

## 🧪 Pruebas Automatizadas

Ejecutar la suite de pruebas de robustez y seguridad:
```powershell
cd backend
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

---

## ✨ Buenas Prácticas Aplicadas

- **Dependency Injection (DI):** Utilizamos el sistema de inyección de dependencias de FastAPI para gestionar sesiones de base de datos (`get_db`) de forma eficiente.
- **Async/Await Everywhere:** Todas las llamadas a Base de Datos y Procesamiento de I/O son asíncronas para maximizar el throughput del servidor.
- **Eager Loading:** Optimización de consultas SQL mediante `joinedload` y `selectinload` para evitar el problema de N+1 consultas.
- **Separación de Concernientes:** La lógica de generación de archivos (PDF/Excel) reside en `services`, fuera de los controladores.

---

## 🚀 Instalación y Ejecución

1. ** Clonar y Entorno Virtual:**
   ```bash
   python -m venv .venv
   source .venv/bin/activate  # En Windows: .venv\Scripts\activate
   ```

2. **Instalar Dependencias:**
   ```bash
   pip install -r requirements.txt
   ```

3. **Variables de Entorno (.env):**
   Configura tu archivo local basado en los requerimientos del sistema:
   ```env
   # Core
   DATABASE_URL=postgresql+asyncpg://user:pass@localhost:5432/viveres_db
   SECRET_KEY=tu_super_secreto
   
   # Storage (Strategy: local | r2)
   STORAGE_MODE=r2
   R2_BUCKET=tu-bucket
   R2_ACCESS_KEY=xxx
   R2_SECRET_KEY=xxx
   R2_ENDPOINT=https://xxx.r2.cloudflarestorage.com
   R2_PUBLIC_URL=https://pub-xxx.r2.dev
   
   # White-Label Config (Valores por defecto si no existen en Base de Datos)
   BUSINESS_NAME="Mi Negocio"
   BUSINESS_PHONE="+584120000000"
   BUSINESS_ADDRESS="Calle Falsa 123"
   ```

   > **Nota sobre Configuración Dinámica:** Los datos comerciales (nombre, RIF, teléfono, dirección, redes), métodos de pago (Pago Móvil, Zelle, Binance, Zinli, PayPal, AirTM) y tarifas de delivery se administran directamente desde la interfaz web (`/settings`) y se persisten en la tabla `settings` de PostgreSQL. Las variables en `.env` sirven únicamente como fallback de arranque inicial.

4. **Levantar el Servidor:**
   ```bash
   uvicorn app.main:app --reload
   ```

---

## ⚙️ Módulo de Configuración Dinámica (`/api/v1/settings`)

El sistema incluye persistencia de configuración del negocio para eliminar la necesidad de editar archivos `.env` por cliente:
- `GET /api/v1/settings/public/config`: Endpoint público y ligero (cacheable) que expone únicamente información segura (datos comerciales, métodos de pago activos para QR/autopago y tarifas de delivery). **Nunca expone credenciales, tokens JWT ni URLs de base de datos.**
- `PUT /api/v1/settings/business-config`: Endpoint restringido exclusivamente a administradores (`verify_roles([UserRole.ADMIN])`) para modificar y persistir en base de datos la información comercial, cuentas de pago y tarifas de envío en tiempo real.
- **Fallback transparente:** Si la base de datos no tiene una clave registrada aún, el controlador resuelve automáticamente los valores configurados en `.env`.

---

## 💾 Módulo de Respaldos Automáticos (`/api/v1/backups`)

El servidor incluye un motor asíncrono de copias de seguridad nativas con **`pg_dump` (PostgreSQL 17)**:
- **Programación Diaria (8:00 AM por defecto):** Una tarea ligera en el `lifespan` de FastAPI verifica cada 15 minutos si corresponde generar el respaldo del día (si la PC se enciende después de las 8:00 AM, lo ejecuta automáticamente en segundo plano sin bloquear el *event loop*).
- **Nomenclatura Transparente:** Cada archivo se guarda en formato comprimido `.dump` dentro de la carpeta privada `backend/backups/` con fecha, hora, tipo (`auto` / `manual`) y descripción (ej. `backup_2026-11-29_08-00-05_auto_auto_0800.dump`).
- **Seguridad y Limpieza:**
  - Todos los endpoints exigen rol `ADMIN`, validan rutas contra *Path Traversal* y registran cada acción en `audit_logs`.
  - Soporta descarga segura (`FileResponse`), eliminación por lotes y limpieza rápida manteniendo solo los últimos N respaldos.

---

## 🌐 Exponer Backend Local con Cloudflare Tunnel (Frontend en la Nube)

Si deseas mantener el **backend y la base de datos corriendo localmente** (on-premise) mientras el **frontend está desplegado en la nube** (por ejemplo, en Vercel), puedes usar **Cloudflare Tunnel (`cloudflared`)** para exponer `http://localhost:8000` mediante HTTPS cifrado sin abrir puertos en tu router:

1. **Instalación como Servicio de Windows (Permanente y Automático):**
   Para que el túnel **nunca se caiga** y arranque solo al iniciar Windows:
   ```powershell
   # Desde el panel Zero Trust (Tunnels), copia el comando de conector:
   cloudflared.exe service install <TOKEN_DEL_TUNNEL>
   ```
   Esto crea el servicio `Cloudflared` en Windows que se auto-recupera de reinicios o fallas eléctricas.
2. **Asociar Ruta Pública en Cloudflare Zero Trust:**
   - En la pestaña **Public Hostnames** del túnel:
     - Subdominio: `api.tudominio.com`
     - Servicio: `HTTP` -> `localhost:8000`
3. **Configurar CORS y Frontend:**
   - En `backend/.env`, incluir el dominio del frontend en la nube en `BACKEND_CORS_ORIGINS`.
   - En el frontend (Vercel), configurar `NEXT_PUBLIC_API_URL=https://api.tudominio.com/api/v1`.

---

## 📑 Documentación de la API

Una vez ejecutado, puedes acceder a la interfaz interactiva (Swagger UI) en:
`http://localhost:8000/docs`

### Nuevos Módulos Operativos y Financieros
- **Control de Caja (`/api/v1/cash-sessions`)**: Apertura/cierre de turnos por usuario, movimientos manuales de gaveta (`in`/`out` en USD/VES), cálculo automático de efectivo esperado y arqueo con historial administrativo.
- **Gastos Operativos (`/api/v1/expenses`)**: CRUD de egresos por categoría (Alquiler, Servicios, Nómina, Fletes, etc.) integrados directamente en `FinancialReportService` (Estado de Resultados, Balance General y Flujo de Efectivo).
- **Cuentas por Cobrar (`/api/v1/credits`)**: Soporte de ventas a crédito (`is_credit: true`) en `/sales/`, seguimiento de saldos pendientes, registro de abonos parciales en USD o Bolívares.
- **Reabastecimiento Automático (`/api/v1/purchases/auto-restock`)**: Detección de productos con `stock_quantity <= min_stock_level` y generación automática de órdenes de compra en borrador (`DRAFT`) agrupadas por proveedor.

---

© 2026 - Proyecto **Viveres App** | Desarrollado por **DaniDev**
