"""
kb.py - Búsqueda de productos por la base de conocimiento de condiciones.

Flujo: mensaje → normalización → alias → condición → productos relacionados.
La tabla `kb_producto_condicion` guarda la relación y su jerarquía:
verificado DESC, rol principal antes que apoyo, prioridad, stock y nombre.

Si la KB no encuentra productos, el llamador debe caer a la búsqueda anterior
por ficha (`database.buscar_producto` / `buscar_por_necesidad`). Este módulo no
reemplaza esas funciones: las complementa detrás del flag KB_BUSQUEDA.
"""
import logging

import libsql_client

from core.config import (LIMITE_PRODUCTOS, MODO_PRUEBA, PRUEBA_PRODUCTOS_IDS,
                         PRUEBA_ENFERMEDADES_IDS, TURSO_URL, TURSO_TOKEN,
                         KB_BUSQUEDA, KB_INCLUIR_OCULTOS,
                         PRODUCTOS_BLOQUEADOS)
from core.kb import elegir_condiciones, filtrar_condiciones_especiales
from core.seguridad_producto import filtrar_no_bloqueados
from core.logs import recortar
from producto.database import _COLUMNAS, _fila_a_dict

logger = logging.getLogger("salus.kb")


async def _consultar(sql: str, parametros: list) -> list:
    """Ejecuta una consulta contra Turso y devuelve filas crudas."""
    async with libsql_client.create_client(url=TURSO_URL, auth_token=TURSO_TOKEN) as db:
        resultado = await db.execute(sql, parametros)
        return resultado.rows


def _marcadores(cantidad: int) -> str:
    return ", ".join("?" for _ in range(cantidad))


def _filtro_modo_prueba(prefijo: str = "p") -> tuple[str, list]:
    """Limita los productos al catálogo de MODO_PRUEBA cuando está activo."""
    if not MODO_PRUEBA or not PRUEBA_PRODUCTOS_IDS:
        return "", []
    return (f" AND {prefijo}.id IN ({_marcadores(len(PRUEBA_PRODUCTOS_IDS))})",
            list(PRUEBA_PRODUCTOS_IDS))


def _filtro_ocultos() -> str:
    """Excluye productos ocultos solo si el negocio lo configura así."""
    return "" if KB_INCLUIR_OCULTOS else " AND IFNULL(p.oculto, 0) = 0"


async def _cargar_alias() -> list[dict]:
    """Carga los alias activos con los datos mínimos de su condición."""
    filas = await _consultar(
        "SELECT c.id, c.nombre, c.tipo, c.nombre_norm, a.alias_norm, "
        "c.sintoma_id, c.enfermedad_id "
        "FROM kb_condiciones c "
        "JOIN kb_condicion_alias a ON a.condicion_id = c.id "
        "WHERE c.activo = 1",
        [],
    )
    return [
        {
            "condicion_id": fila[0],
            "nombre": fila[1],
            "tipo": fila[2],
            "nombre_norm": fila[3],
            "alias_norm": fila[4],
            "sintoma_id": fila[5],
            "enfermedad_id": fila[6],
        }
        for fila in filas
    ]


async def _productos_de_condiciones(condiciones: list[int], grupo: str,
                                    limite: int) -> list[dict]:
    """Productos relacionados con las condiciones, ya ordenados por la KB."""
    if not condiciones:
        return []
    filtro_prueba, parametros_prueba = _filtro_modo_prueba("p")
    filtro_bloqueados = ""
    parametros_bloqueados = []
    if PRODUCTOS_BLOQUEADOS:
        filtro_bloqueados = (" AND p.id NOT IN ("
                             + _marcadores(len(PRODUCTOS_BLOQUEADOS)) + ")")
        parametros_bloqueados = list(PRODUCTOS_BLOQUEADOS)
    sql = f"""
    SELECT {_COLUMNAS}, p.id, pc.condicion_id, pc.rol, pc.verificado, pc.prioridad
    FROM kb_producto_condicion pc
    JOIN productos AS p ON p.id = pc.producto_id
    WHERE pc.condicion_id IN ({_marcadores(len(condiciones))})
      {filtro_prueba}{filtro_bloqueados}{_filtro_ocultos()}
    ORDER BY
        pc.verificado DESC,
        CASE pc.fuente
            WHEN 'negocio' THEN 0
            WHEN 'ficha' THEN 1
            WHEN 'fabricante' THEN 2
            WHEN 'tratamiento_previo' THEN 3
            ELSE 4
        END,
        CASE pc.rol WHEN 'principal' THEN 0 ELSE 1 END,
        pc.prioridad DESC,
        CASE WHEN p.stock > 0 THEN 0 ELSE 1 END,
        p.nombre_producto ASC
    LIMIT ?
    """
    filas = await _consultar(
        sql, list(condiciones) + parametros_prueba + parametros_bloqueados
        + [max(1, limite)])
    productos = []
    for fila in filas:
        producto = _fila_a_dict(fila[:14])
        producto["_kb_producto_id"] = fila[14]
        producto["_kb_condicion_id"] = fila[15]
        producto["_kb_rol"] = fila[16]
        producto["_kb_verificado"] = fila[17]
        producto["_kb_prioridad"] = fila[18]
        producto["_kb_grupo"] = grupo
        productos.append(producto)
    return productos


async def _enfermedades_de_sintomas(sintomas: list[int]) -> list[int]:
    """Enfermedades existentes que contienen los síntomas detectados."""
    if not sintomas:
        return []
    filtro = ""
    parametros = list(sintomas)
    if MODO_PRUEBA and PRUEBA_ENFERMEDADES_IDS:
        filtro = f" AND enfermedad_id IN ({_marcadores(len(PRUEBA_ENFERMEDADES_IDS))})"
        parametros += list(PRUEBA_ENFERMEDADES_IDS)
    filas = await _consultar(
        "SELECT DISTINCT enfermedad_id FROM enf_enfermedad_sintoma "
        f"WHERE sintoma_id IN ({_marcadores(len(sintomas))}){filtro}",
        parametros,
    )
    return [int(fila[0]) for fila in filas if fila[0] is not None]


async def _condiciones_de_enfermedades(enfermedades: list[int]) -> list[int]:
    """IDs de condiciones de tipo enfermedad para esas enfermedades."""
    if not enfermedades:
        return []
    filas = await _consultar(
        "SELECT id FROM kb_condiciones "
        f"WHERE tipo = 'enfermedad' AND activo = 1 "
        f"AND enfermedad_id IN ({_marcadores(len(enfermedades))})",
        list(enfermedades),
    )
    return [int(fila[0]) for fila in filas]


def _deduplicar(productos: list[dict]) -> list[dict]:
    """Conserva la mejor fila por producto, respetando el orden recibido."""
    vistos = set()
    unicos = []
    for producto in productos:
        clave = producto.get("_kb_producto_id") or producto.get("nombre")
        if clave in vistos:
            continue
        vistos.add(clave)
        unicos.append(producto)
    return unicos


async def buscar_por_kb(mensaje: str) -> tuple[list[dict], list[dict]]:
    """
    Devuelve (productos, condiciones) para el mensaje.

    Los productos salen ordenados por la relación KB. Si la condición es un
    síntoma sin productos directos, se completa con los productos de las
    enfermedades que contienen ese síntoma (usando las tablas existentes).
    Si no hay coincidencias, devuelve ([], condiciones) para que el llamador
    pueda usar los nombres de condición como términos de la búsqueda anterior.
    """
    if not KB_BUSQUEDA:
        return [], []
    try:
        filas_alias = await _cargar_alias()
    except Exception as e:
        logger.warning("KB | no se pudieron cargar los alias: %s", e)
        return [], []

    condiciones = elegir_condiciones(mensaje, filas_alias)
    condiciones = filtrar_condiciones_especiales(mensaje, condiciones)
    if not condiciones:
        return [], []

    meta = {int(fila["condicion_id"]): fila for fila in filas_alias}
    alias_por_condicion: dict[int, list[str]] = {}
    for fila in filas_alias:
        try:
            condicion_id = int(fila["condicion_id"])
        except (KeyError, TypeError, ValueError):
            continue
        alias = (fila.get("alias_norm") or "").strip()
        if alias and alias not in alias_por_condicion.setdefault(condicion_id, []):
            alias_por_condicion[condicion_id].append(alias)
    for condicion in condiciones:
        datos = meta.get(int(condicion["condicion_id"]), {})
        condicion["sintoma_id"] = datos.get("sintoma_id")
        condicion["enfermedad_id"] = datos.get("enfermedad_id")
        condicion["aliases"] = alias_por_condicion.get(
            int(condicion["condicion_id"]), [])

    ids_directos = [int(c["condicion_id"]) for c in condiciones]
    productos = await _productos_de_condiciones(
        ids_directos, "directo", LIMITE_PRODUCTOS * 4)
    productos = _deduplicar(productos)

    # Síntoma sin productos directos: se apoya en sus enfermedades.
    if not productos:
        sintomas = []
        for condicion in condiciones:
            if condicion.get("tipo") == "sintoma" and condicion.get("sintoma_id"):
                sintomas.append(int(condicion["sintoma_id"]))
        if sintomas:
            enfermedades = await _enfermedades_de_sintomas(sorted(set(sintomas)))
            ids_enfermedades = await _condiciones_de_enfermedades(enfermedades)
            ids_enfermedades = [i for i in ids_enfermedades if i not in ids_directos]
            if ids_enfermedades:
                inferidos = await _productos_de_condiciones(
                    ids_enfermedades, "inferido", LIMITE_PRODUCTOS * 4)
                productos.extend(inferidos)
                productos = _deduplicar(productos)

    logger.info("KB | mensaje=%r | condiciones=%s | productos=%d",
                recortar(mensaje, 100),
                [(c["nombre"], c["puntaje"]) for c in condiciones[:4]],
                len(productos))
    return filtrar_no_bloqueados(productos)[:LIMITE_PRODUCTOS], condiciones


def formatear_recomendacion(productos: list[dict], condiciones: list[dict],
                            maximo: int = 3) -> str:
    """Mensaje breve con hasta `maximo` productos y oferta de tratamiento."""
    nombre_condicion = condiciones[0]["nombre"] if condiciones else "lo que necesitas"
    lineas = [f"Para {nombre_condicion} te puedo recomendar:"]
    for producto in productos[:max(1, maximo)]:
        precio = f" — {producto['precio']}" if producto.get("precio") else ""
        enlace = f" {producto['enlace']}" if producto.get("enlace") else ""
        lineas.append(f"• {producto.get('nombre', 'Producto')}{precio}{enlace}")
    lineas.append("Si quieres, puedo armarte un tratamiento; para eso primero "
                  "reviso tu historial clínico.")
    return "\n".join(lineas)
