# 📖 Wiki Técnica - Backend: Viveres App

Esta Wiki proporciona detalles profundos sobre el funcionamiento interno del servidor de **Viveres App**.

Arquitecto de Solución: **DaniDev**

---

## 💾 Modelo de Datos - Base de Datos (PostgreSQL)

El sistema utiliza un esquema relacional optimizado con las siguientes entidades principales (16 tablas):

### Entidades Core
| Tabla | Propósito |
|---|---|
| `users` | Gestión de administradores, cajeros y personal de inventario. |
| `products` | Catálogo maestro de productos con códigos de barra, precios en USD y toggles de IVA web. |
| `customers` | Registro de clientes (cédula, nombre, contacto) para ventas y pedidos. |

### Operaciones Financieras
| Tabla | Propósito |
|---|---|
| `sales` | Cabecera de transacciones completadas. |
| `sale_items` | Detalles de cada ítem vendido (captura precio y margen histórico). |
| `payments` | Registro multimoneda (USD, BS) de cada pago de una venta. |
| `exchange_rates` | Historial de tasas de cambio (BCV, Paralelo/USDT). |
| `sale_returns` / `sale_return_items` | Registro de devoluciones parciales/totales y notas de crédito. |
| `sale_exchanges` / `sale_exchange_items_*` | Registro de cambios de productos (devueltos vs. entregados y diferencia). |
| `deliveries` | Control de envíos, repartidores asignados y costos de delivery. |
| `web_orders` / `web_order_items` | Pedidos realizados desde el catálogo público web. |
| `settings` | Configuración dinámica persistente (JSON key-value) para datos de negocio, cuentas de pago y tarifas. |

### Flujo de Compras e Inventario
| Tabla | Propósito |
|---|---|
| `providers` | Listado de proveedores y sus RIF. |
| `purchase_orders` | Órdenes generadas para reponer stock. |
| `purchase_items` | Productos solicitados vs. productos recibidos. |
| `inventory_adjustments` | Registro de mermas, robos o devoluciones. |

---

## 📈 Lógica de Reportes y Cálculos

### Cálculo de Ganancia
La ganancia no es simplemente estática. Se calcula en el servidor mediante:
`Ganancia = ∑ (Precio_Venta_USD - Precio_Costo_USD) * Cantidad_Vendida`
Esto permite ver la utilidad neta real descontando el costo del producto al momento de la venta.

### Conversión de Moneda
El sistema calcula el total en Bolívares (BS) dinámicamente:
`Total_BS = Total_Venta_USD * Mayor_Tasa_Aplicada_en_Pagos`
Esto garantiza que el reporte refleje la realidad de los pagos recibidos si hubo múltiples divisas.

---

## 📡 Endpoints Estratégicos (`/api/v1`)

### `/reports`
- `GET /sales/export`: Genera reportes detallados en PDF (ReportLab) o Excel (OpenPyxl) con filtros de fecha. Incluye totales de IVA y Ganancias.
- `GET /inventory/export`: Genera listado de existencias con valorización de inventario.
- `GET /financial/income-statement/export`: Estado de Resultados (Ganancias y Pérdidas) en PDF o Excel con montos en USD y Bs.
- `GET /financial/balance-sheet/export`: Balance General Simplificado (Activos, Pasivos y Patrimonio Neto) en PDF o Excel.
- `GET /financial/cash-flow/export`: Estado de Flujo de Efectivo (Entradas por método de pago vs Salidas) en PDF o Excel.

### `/pos` (en `/sales`)
- `POST /`: Registra una nueva venta, resta stock automáticamente, crea registros de pago y genera el comprobante digital.
- `POST /{id}/returns`: Procesa una devolución parcial o total, reingresa stock al inventario y genera código de nota de crédito.
- `POST /{id}/exchanges`: Procesa un cambio de productos (entradas y salidas de stock y cálculo de diferencia).

### `/rates`
- `GET /`: Lista las tasas registradas (BCV y Paralelo/USDT).
- `POST /refresh`: Sincroniza las tasas actualizadas desde los proveedores configurados.

### `/settings`
- `GET /public/config`: Devuelve la proyección pública de configuración (`business`, `payment_methods`, `delivery_fees`). Endpoint público y seguro para autopago y comprobantes.
- `GET /`: Lista todas las configuraciones en base de datos (requiere autenticación).
- `GET /{key}`: Obtiene una configuración específica por clave.
- `PUT /{key}`: Actualiza o inserta un registro de clave validada en la lista permitida (`ALLOWED_SETTING_KEYS`).
- `PUT /business-config`: Endpoint integral administrativo (requiere rol `ADMIN`) para actualizar información comercial, pasarelas de pago digitales y costos de despacho. Valida schemas Pydantic y actualiza atómicamente la tabla `settings`.

### `/backups` (Solo Administrador)
- `GET /`: Lista los archivos `.dump` almacenados en `backend/backups/` con tamaño, fecha, tipo (`auto` | `manual`), descripción y configuración de programación.
- `POST /create`: Ejecuta `pg_dump -F c -Z 6` de forma asíncrona sin bloquear el *event loop* para crear un respaldo manual con descripción personalizada.
- `PUT /config`: Configura hora/minuto de ejecución diaria (por defecto `08:00`), activación y retención máxima.
- `GET /download/{filename}`: Descarga segura validando estrictamente el nombre del archivo contra *Path Traversal*.
- `POST /bulk-delete` & `POST /cleanup`: Eliminación por lotes o limpieza rápida conservando los últimos N respaldos, auditando toda operación en `audit_logs`.

### `/cash-sessions` (Cajeros y Administrador)
- `GET /active`, `POST /open`, `POST /{id}/movements`, `POST /{id}/close`, `GET /history` (Admin): Control de turnos de caja con cálculo en vivo de ventas en efectivo (`Efectivo_USD`, `Efectivo_BS`), movimientos manuales y arqueo con diferencia USD/Bs.

### `/expenses` (Solo Administrador)
- `GET /`, `POST /`, `DELETE /{id}`: Registro de gastos operativos por categoría y moneda, descontados automáticamente en `FinancialReportService` (`compute_income_statement`, `compute_balance_sheet`, `compute_cash_flow`).

### `/credits` (Cajeros y Administrador)
- `GET /`, `POST /{id}/payments`: Gestión de cuentas por cobrar ("fiado") generadas desde `/sales/` cuando `is_credit=true`, permitiendo abonos parciales en USD o VES y actualización de estado (`pending`, `partial`, `paid`).

### `/purchases/auto-restock` (Admin / Inventario)
- `POST /auto-restock`: Escanea productos con `stock_quantity <= min_stock_level` y crea órdenes de compra `DRAFT` agrupadas por proveedor.

---

## 🛠️ Automatizaciones (Triggers)
Hemos implementado disparadores en SQL para minimizar errores humanos:
- **`trg_actualizar_precio`**: Siempre que se modifica el costo de un producto o su margen, la base de datos recalcula el `price_usd` instantáneamente.

---

## 🛡️ Mejores Prácticas de Ingeniería
- **Manejo de Errores Global:** Todos los errores se capturan y devuelven en formato JSON estandarizado para que el frontend pueda mostrarlos amigablemente.
- **Transacciones CRUD:** Se utilizan transacciones ACID para asegurar que, si falla el registro de un pago, no se descuente el stock del producto erróneamente.

---

© 2026 - **Viveres App Wiki** | **DaniDev software Engineer**
