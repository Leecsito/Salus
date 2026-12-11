"""
database.py — Consultas y escritura de la fase venta.

SELECT para cargar productos/promos y una ÚNICA transacción para registrar el
pedido:

1. INSERT en `clientes` (cliente anónimo web).
2. SELECT COUNT de facturas del día + INSERT en `facturas`.
3. INSERT en `factura_items` por cada producto.
4. COMMIT.

No se crean tablas ni se modifica el esquema. No se escriben datos de salud:
la factura y los ítems solo contienen IDs de producto, cantidades y precios.
"""
import asyncio
import itertools
import logging
import threading
from datetime import datetime, timedelta, timezone

import libsql_client
from libsql_client import Statement

from core.config import (TURSO_URL, TURSO_TOKEN, TURSO_TOKEN_ESCRITURA,
                         MODO_PRUEBA, PRUEBA_PRODUCTOS_IDS,
                         EVAL_SIMULAR_PEDIDO, PRODUCTOS_BLOQUEADOS)

logger = logging.getLogger("salus.venta.database")

# La tienda genera el ID con la fecha local del cliente (Ecuador, UTC-5).
# El servidor de Render suele estar en UTC; se fija Ecuador para mantener la
# misma secuencia diaria que el checkout web.
_ZONA_ECUADOR = timezone(timedelta(hours=-5))

SQL_RESOLVER = """
SELECT p.id, p.slug, p.nombre_producto
FROM productos AS p
WHERE {condiciones}{filtro_prueba}
"""

SQL_PRODUCTOS = """
SELECT p.id, p.nombre_producto, p.precio1, p.slug, p.stock, p.oculto,
       (
           SELECT MIN(pc.tipo_promo)
           FROM producto_categoria AS pc
           WHERE pc.producto_id = p.id
             AND pc.tipo_promo IS NOT NULL
             AND pc.tipo_promo != ''
       ) AS tipo_promo,
       (
           SELECT MIN(pc.valor_promo)
           FROM producto_categoria AS pc
           WHERE pc.producto_id = p.id
             AND pc.tipo_promo IS NOT NULL
             AND pc.tipo_promo != ''
       ) AS valor_promo,
       (
           SELECT MIN(pc.descripcion_promo)
           FROM producto_categoria AS pc
           WHERE pc.producto_id = p.id
             AND pc.tipo_promo IS NOT NULL
             AND pc.tipo_promo != ''
       ) AS descripcion_promo
FROM productos AS p
WHERE p.id IN ({marcadores}){filtro_prueba}
"""


def _marcadores(cantidad: int) -> str:
    return ", ".join("?" for _ in range(cantidad))


def _filtro_modo_prueba() -> tuple[str, list]:
    """Fragmento SQL y parámetros que limitan el catálogo al MODO_PRUEBA."""
    if not MODO_PRUEBA or not PRUEBA_PRODUCTOS_IDS:
        return "", []
    return (f" AND p.id IN ({_marcadores(len(PRUEBA_PRODUCTOS_IDS))})",
            list(PRUEBA_PRODUCTOS_IDS))


def _entero(valor, defecto=0) -> int:
    try:
        return int(valor)
    except (TypeError, ValueError):
        return defecto


def _texto(valor) -> str:
    return str(valor or "").strip()


async def _consultar(sql: str, parametros: list) -> list:
    async with libsql_client.create_client(url=TURSO_URL, auth_token=TURSO_TOKEN) as db:
        resultado = await db.execute(sql, parametros)
        return list(resultado.rows)


async def _resolver_items(items: list) -> list[tuple[int, int]]:
    """Resuelve IDs, slugs o nombres de la semilla a (producto_id, cantidad)."""
    ids, slugs, nombres = [], [], []
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("producto_id") is not None:
            try:
                ids.append(int(item["producto_id"]))
            except (TypeError, ValueError):
                pass
        if item.get("slug"):
            slugs.append(str(item["slug"]).strip())
        if item.get("nombre"):
            nombres.append(str(item["nombre"]).strip())

    ids = list(dict.fromkeys(ids))
    slugs = list(dict.fromkeys(slugs))
    nombres = list(dict.fromkeys(nombres))
    condiciones, parametros = [], []
    if ids:
        condiciones.append(f"p.id IN ({_marcadores(len(ids))})")
        parametros.extend(ids)
    if slugs:
        condiciones.append(f"p.slug IN ({_marcadores(len(slugs))})")
        parametros.extend(slugs)
    if nombres:
        condiciones.append(f"p.nombre_producto IN ({_marcadores(len(nombres))})")
        parametros.extend(nombres)
    if not condiciones:
        return []

    filtro_prueba, parametros_prueba = _filtro_modo_prueba()
    filas = await _consultar(
        SQL_RESOLVER.format(condiciones=" OR ".join(condiciones),
                            filtro_prueba=filtro_prueba),
        parametros + parametros_prueba)
    por_id, por_slug, por_nombre = {}, {}, {}
    for fila in filas:
        pid = _entero(fila[0])
        slug = _texto(fila[1])
        nombre = _texto(fila[2])
        if pid:
            por_id[pid] = pid
        if slug:
            por_slug[slug] = pid
        if nombre:
            por_nombre[nombre] = pid

    cantidades = {}
    orden = []
    for item in items:
        if not isinstance(item, dict):
            continue
        pid = None
        if item.get("producto_id") is not None:
            try:
                pid = por_id.get(int(item["producto_id"]))
            except (TypeError, ValueError):
                pid = None
        if not pid and item.get("slug"):
            pid = por_slug.get(str(item["slug"]).strip())
        if not pid and item.get("nombre"):
            pid = por_nombre.get(str(item["nombre"]).strip())
        if not pid:
            continue
        if pid in PRODUCTOS_BLOQUEADOS:
            continue
        cantidad = max(1, _entero(item.get("cantidad"), 1))
        if pid not in cantidades:
            cantidades[pid] = 0
            orden.append(pid)
        cantidades[pid] += cantidad
    return [(pid, cantidades[pid]) for pid in orden]


async def _cargar_detalles(producto_ids: list[int]) -> list[dict]:
    producto_ids = [pid for pid in producto_ids
                    if pid not in PRODUCTOS_BLOQUEADOS]
    filtro_prueba, parametros_prueba = _filtro_modo_prueba()
    filas = await _consultar(
        SQL_PRODUCTOS.format(marcadores=_marcadores(len(producto_ids)),
                             filtro_prueba=filtro_prueba),
        list(producto_ids) + parametros_prueba)
    productos = []
    for fila in filas:
        stock = _entero(fila[4])
        productos.append({
            "id": _entero(fila[0]),
            "nombre": _texto(fila[1]) or "Producto sin nombre",
            "precio1": fila[2],
            "slug": _texto(fila[3]),
            "stock": stock,
            "oculto": _entero(fila[5]),
            "disponible": stock > 0,
            "tipo_promo": _texto(fila[6]) or None,
            "valor_promo": fila[7],
            "descripcion_promo": _texto(fila[8]),
        })
    return productos


async def cargar_productos(items: list) -> list[dict]:
    """
    Carga productos actuales y sus promos (MIN por producto). Devuelve cada
    producto con la cantidad acumulada de la semilla.
    """
    if not items:
        return []
    permitidos = set(PRUEBA_PRODUCTOS_IDS) if MODO_PRUEBA else None
    if permitidos is not None:
        filtrados = []
        for item in items:
            if not isinstance(item, dict):
                filtrados.append(item)
                continue
            if item.get("producto_id") is not None:
                try:
                    pid = int(item["producto_id"])
                except (TypeError, ValueError):
                    pid = None
                if pid is not None and pid not in permitidos:
                    logger.warning(
                        "Venta DB | producto %s fuera de MODO_PRUEBA, descartado", pid)
                    continue
            filtrados.append(item)
        items = filtrados
        if not items:
            return []
    resueltos = await _resolver_items(items)
    if not resueltos:
        logger.warning("Venta DB | no se resolvieron productos de la semilla")
        return []
    detalles = await _cargar_detalles([pid for pid, _ in resueltos])
    por_id = {p["id"]: p for p in detalles}
    salida = []
    for pid, cantidad in resueltos:
        if permitidos is not None and pid not in permitidos:
            logger.warning("Venta DB | producto %s fuera de MODO_PRUEBA, descartado", pid)
            continue
        producto = por_id.get(pid)
        if producto:
            salida.append({**producto, "cantidad": cantidad})
    logger.info("Venta DB | productos=%d | promos=%d",
                len(salida), sum(1 for p in salida if p.get("tipo_promo")))
    return salida


def _prefijo_factura(fecha: datetime | None = None) -> str:
    fecha = fecha or datetime.now(_ZONA_ECUADOR)
    return f"NG{fecha:%Y%m%d}"


# ── Simulación de pedidos (evaluación de tesis) ──────────────────────────────
# Secuencia en memoria por proceso; el ID simulado nunca se escribe en Turso.
_SECUENCIA_SIMULADA = itertools.count(1)
_CANDADO_SIMULADO = threading.Lock()


def _factura_simulada(fecha: datetime | None = None) -> str:
    fecha = fecha or datetime.now(_ZONA_ECUADOR)
    with _CANDADO_SIMULADO:
        secuencia = next(_SECUENCIA_SIMULADA)
    return f"NGSIM{fecha:%Y%m%d}{secuencia:05d}"


async def _contar_facturas(prefijo: str) -> int:
    filas = await _consultar(
        "SELECT COUNT(*) AS total FROM facturas WHERE id LIKE ?",
        [f"{prefijo}%"])
    return _entero(filas[0][0]) if filas and filas[0] else 0


async def confirmar_pedido(items: list[dict], subtotal: float, descuento: float,
                           total: float, pin: str, afiliado_id: int | None = None,
                           fecha: datetime | None = None) -> dict:
    """
    Registra cliente, factura e ítems en UNA transacción/pipeline.

    `db.batch` de libsql envía BEGIN + las sentencias + COMMIT condicional y
    ROLLBACK automático si alguna falla. Así no queda un cliente/factura a
    medias si la escritura falla. Si algo falla, se relanza la excepción y el
    llamador NO debe mostrar el PIN.

    El ID se calcula con el mismo formato y secuencia que la tienda:
    prefijo NG+AAAAMMDD y COUNT de facturas del día + 1.
    """
    if not items:
        raise ValueError("El pedido no tiene productos.")
    if EVAL_SIMULAR_PEDIDO:
        factura_id = _factura_simulada(fecha)
        logger.info(
            "Venta DB | SIMULACIÓN de pedido (EVAL_SIMULAR_PEDIDO=1) | "
            "factura=%s | items=%d | sin escritura en Turso",
            factura_id, len(items))
        return {"factura_id": factura_id, "cliente_id": -1,
                "pin": str(pin), "simulado": True}
    prefijo = _prefijo_factura(fecha)
    total_dia = await _contar_facturas(prefijo)
    factura_id = f"{prefijo}{total_dia + 1:05d}"

    sentencias = [
        Statement(
            "INSERT INTO clientes (nombre, telefono, email, direccion) "
            "VALUES ('Cliente Web (Sin Registro)', "
            "'web_' || abs(random()), '', '')"),
        Statement(
            "INSERT INTO facturas "
            "(id, cliente_id, usuario_id, afiliado_id, estado, subtotal, "
            " descuento, total, clave_pedido) "
            "VALUES (?, last_insert_rowid(), NULL, ?, 'solicitado', ?, ?, ?, ?)",
            [factura_id, afiliado_id,
             round(float(subtotal), 2), round(float(descuento), 2),
             round(float(total), 2), str(pin)]),
    ]
    for item in items:
        sentencias.append(Statement(
            "INSERT INTO factura_items "
            "(factura_id, producto_id, cantidad, precio_unitario, subtotal) "
            "VALUES (?, ?, ?, ?, ?)",
            [factura_id, _entero(item.get("producto_id")),
             _entero(item.get("cantidad")),
             round(float(item.get("precio_unitario") or 0), 2),
             round(float(item.get("subtotal") or 0), 2)]))

    async with libsql_client.create_client(
            url=TURSO_URL, auth_token=TURSO_TOKEN_ESCRITURA) as db:
        resultados = await db.batch(sentencias)

    cliente_id = resultados[0].last_insert_rowid if resultados else None
    if not cliente_id:
        # No debería ocurrir: el batch ya confirmó. Se informa para que el
        # llamador no muestre un PIN sin cliente asociado.
        raise RuntimeError("No se pudo confirmar el cliente anónimo.")
    logger.info("Venta DB | factura=%s | items=%d | afiliado=%s",
                factura_id, len(items), "sí" if afiliado_id else "no")
    return {"factura_id": factura_id, "cliente_id": cliente_id, "pin": pin}
