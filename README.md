# Impulso 3D · Pedidos y stock

Panel local para organizar producción 3D de un pequeño taller. Registra consumibles, movimientos, pedidos de múltiples materiales, reservas y consumo real. Interfaz en español, sin dependencias de frontend. Ejemplos ficticios; el repositorio no contiene datos reales de clientes, inventarios ni pedidos.

## Inicio rápido

Python 3.12 recomendado:

```sh
python -m venv .venv
# Linux/macOS
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Abrí http://127.0.0.1:8000. La documentación OpenAPI está en /docs. La base SQLite nueva se crea en var/stock.sqlite3 (ignorada por Git).

### Demostración ficticia opcional

```sh
python demo.py
# Linux/macOS:
IMPULSO_DB=var/demo.sqlite3 python -m uvicorn main:app --host 127.0.0.1 --port 8000
# PowerShell: $env:IMPULSO_DB="var/demo.sqlite3"; python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

El script se niega a sobrescribir una base existente.

## Flujo

1. Alta del material en gramos o unidades enteras.
2. Ingreso del stock físico con un movimiento positivo.
3. Creación del pedido con uno o varios consumibles (por ejemplo 220 g de PLA y una caja).
4. Reserva atómica: si falta un material, no se reserva ninguno.
5. Completar descuenta el stock físico y libera la reserva; cancelar libera la reserva sin consumo.

Disponibilidad = stock físico − reservado. No se permiten salidas manuales que comprometan reservas. Un pedido completado o cancelado no vuelve a abrirse. Esquema SQLite con restricciones, FK, transacciones BEGIN IMMEDIATE y auditoría de movimientos. IDs y fechas asignadas por servidor.

## API

| Método | Ruta | Función |
| --- | --- | --- |
| GET | /api/materials | Inventario |
| POST | /api/materials | Agregar material |
| POST | /api/materials/{id}/movements | Movimiento manual |
| GET | /api/orders | Pedidos e ítems |
| POST | /api/orders | Crear pedido |
| POST | /api/orders/{id}/transition | reserve, complete, cancel |
| GET | /api/movements | Últimos 200 movimientos |

Mutaciones JSON requieren `X-Impulso-Write: 1`. Ejemplo:

```sh
curl -X POST http://127.0.0.1:8000/api/materials -H 'Content-Type: application/json' -H 'X-Impulso-Write: 1' -d '{"name":"PETG","unit":"g"}'
```

## Verificación

Tres pases reproducibles:
- Funcional: 5 pruebas.
- Adversarial: 6 pruebas (stock comprometido, carreras, rollback, transiciones repetidas, tipos/cantidades inválidos, origen cruzado).
- Regresión integral: 13 pruebas en total, incluye persistencia tras reinicio, conciliación con movimientos, recursos UI/OpenAPI.
- Sintaxis de JavaScript: `node --check static/app.js`.

```sh
python -m unittest tests.test_app.Functional -v
python -m unittest tests.test_app.Adversarial -v
python -m unittest discover -v
```

Verificados en Python 3.12.16 y dependencias fijadas. La prueba integral utiliza TestClient real sobre SQLite temporal; no se afirma que exista un despliegue público. CI incluida, no ejecutada remotamente.

## Alcance

MVP de una sola estación, no preparado para Internet: sin login, roles, backups, facturación, edición de pedidos, paginación del historial o gestión de productos terminados. El material representa stock de consumibles, no SKU de venta. El encabezado de escritura y comprobación de origen mitigan CSRF de navegador, **no son autenticación**. Ejecutar sólo en loopback; para producción se requiere diseño de autenticación, autorización, TLS, límites de petición y copias verificadas.

También se verificó un servidor Uvicorn local con peticiones HTTP reales a la página, el inventario y los pedidos de la base de demostración. La ejecución visual del navegador no pudo realizarse: el ejecutable Chromium del entorno no estaba instalado completamente. El diseño responsive no se probó visualmente.
