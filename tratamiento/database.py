"""
database.py — Consultas SELECT para la fase de tratamiento.

Consulta las tablas existentes de Turso:
  - enf_enfermedades / enf_enfermedad_sintoma / enf_sintomas
  - tratamientos / tratamiento_productos / productos
  - enf_enfermedad_precaucion

No crea ni modifica tablas. El único cambio de esquema del proyecto es la
columna `codigo_cie10` de `enf_enfermedades`, que agrega `migracion_cie10.py`.

Contratos:
- buscar_enfermedades(sintoma_ids) -> list[dict]
- buscar_tratamientos(enfermedad_ids) -> dict[enfermedad_id, list[tratamiento]]
- buscar_precauciones(enfermedad_ids) -> dict[enfermedad_id, list[str]]
"""
import logging

import libsql_client

from core.config import (TURSO_URL, TURSO_TOKEN, MODO_PRUEBA,
                         PRUEBA_PRODUCTOS_IDS, PRUEBA_ENFERMEDADES_IDS,
                         PRODUCTOS_BLOQUEADOS)

logger = logging.getLogger("salus.tratamiento.database")

MAX_ENFERMEDADES = 3

# Enfermedades compatibles ordenadas por la suma del peso de los síntomas que
# coinciden. `GROUP_CONCAT` resume los síntomas para mostrarlos al cliente.
SQL_ENFERMEDADES = """
SELECT e.id, e.nombre, e.descripcion, e.codigo_cie10,
       SUM(s.peso) AS puntuacion,
       COUNT(*) AS coincidencias,
       GROUP_CONCAT(s.nombre, ' | ') AS sintomas
FROM enf_enfermedades AS e
JOIN enf_enfermedad_sintoma AS es ON es.enfermedad_id = e.id
JOIN enf_sintomas AS s ON s.id = es.sintoma_id
WHERE es.sintoma_id IN ({marcadores}){filtro_prueba}
GROUP BY e.id, e.nombre, e.descripcion, e.codigo_cie10
ORDER BY puntuacion DESC, coincidencias DESC, e.nombre ASC
LIMIT ?
"""

# Variante para bases donde todavía no se ejecutó la migración de CIE-10.
SQL_ENFERMEDADES_SIN_CIE10 = """
SELECT e.id, e.nombre, e.descripcion,
       SUM(s.peso) AS puntuacion,
       COUNT(*) AS coincidencias,
       GROUP_CONCAT(s.nombre, ' | ') AS sintomas
FROM enf_enfermedades AS e
JOIN enf_enfermedad_sintoma AS es ON es.enfermedad_id = e.id
JOIN enf_sintomas AS s ON s.id = es.sintoma_id
WHERE es.sintoma_id IN ({marcadores}){filtro_prueba}
GROUP BY e.id, e.nombre, e.descripcion
ORDER BY puntuacion DESC, coincidencias DESC, e.nombre ASC
LIMIT ?
"""

SQL_TRATAMIENTOS = """
SELECT t.id, t.enfermedad_id, t.nombre, t.descripcion, t.tipo, t.duracion_dias,
       tp.id AS tp_id, tp.dosis AS tp_dosis, tp.frecuencia,
       tp.duracion_dias AS tp_duracion_dias, tp.orden,
       p.id AS producto_id, p.nombre_producto, p.marca,
       p.descripcion AS producto_descripcion, p.precio1, p.slug,
       p.para_que_sirve, p.como_tomar, p.dosis AS producto_dosis,
       p.via_administracion, p.edad_recomendada, p.contraindicaciones,
       p.advertencias, p.recomendaciones, p.stock, p.oculto
FROM tratamientos AS t
LEFT JOIN tratamiento_productos AS tp ON tp.tratamiento_id = t.id
LEFT JOIN productos AS p ON p.id = tp.producto_id{filtro_prueba}
WHERE t.enfermedad_id IN ({marcadores})
ORDER BY t.enfermedad_id ASC, t.id ASC,
         COALESCE(tp.orden, 9999) ASC, tp.id ASC
"""

SQL_PRECAUCIONES = """
SELECT enfermedad_id, precaucion
FROM enf_enfermedad_precaucion
WHERE enfermedad_id IN ({marcadores})
ORDER BY enfermedad_id ASC, id ASC
"""


def _marcadores(cantidad: int) -> str:
    return ", ".join("?" for _ in range(cantidad))


def _filtro_prueba_productos() -> tuple[str, list]:
    """Filtro de productos del MODO_PRUEBA (si está activo)."""
    if not MODO_PRUEBA or not PRUEBA_PRODUCTOS_IDS:
        return "", []
    return (f" AND p.id IN ({_marcadores(len(PRUEBA_PRODUCTOS_IDS))})",
            list(PRUEBA_PRODUCTOS_IDS))


def _filtro_prueba_enfermedades() -> tuple[str, list]:
    """Filtro de enfermedades del MODO_PRUEBA (si está activo)."""
    if not MODO_PRUEBA or not PRUEBA_ENFERMEDADES_IDS:
        return "", []
    return (f" AND e.id IN ({_marcadores(len(PRUEBA_ENFERMEDADES_IDS))})",
            list(PRUEBA_ENFERMEDADES_IDS))


def _ids_unicos(valores) -> list[int]:
    ids = []
    vistos = set()
    for valor in valores or []:
        try:
            numero = int(valor)
        except (TypeError, ValueError):
            continue
        if numero not in vistos:
            ids.append(numero)
            vistos.add(numero)
    return ids


def _texto(valor) -> str:
    return str(valor or "").strip()


def _entero(valor, defecto=0) -> int:
    try:
        return int(valor)
    except (TypeError, ValueError):
        return defecto


def _precio(valor) -> str:
    try:
        return f"${float(valor):.2f}"
    except (TypeError, ValueError):
        return _texto(valor)


def _enlace(slug) -> str | None:
    slug = _texto(slug)
    if not slug:
        return None
    return f"https://www.naturesgreenec.com/producto/{slug}"


async def _consultar(sql: str, parametros: list) -> list:
    async with libsql_client.create_client(url=TURSO_URL, auth_token=TURSO_TOKEN) as db:
        resultado = await db.execute(sql, parametros)
        return list(resultado.rows)


async def buscar_enfermedades(sintoma_ids, limite: int = MAX_ENFERMEDADES) -> list:
    """
    Devuelve hasta `limite` enfermedades compatibles con los síntomas, ordenadas
    por la suma de `enf_sintomas.peso` y luego por número de coincidencias.
    """
    ids = _ids_unicos(sintoma_ids)
    if not ids:
        return []
    limite = max(1, min(_entero(limite, MAX_ENFERMEDADES), 10))
    marcadores = _marcadores(len(ids))
    filtro_prueba, parametros_prueba = _filtro_prueba_enfermedades()
    parametros = list(ids) + parametros_prueba + [limite]

    try:
        filas = await _consultar(
            SQL_ENFERMEDADES.format(marcadores=marcadores, filtro_prueba=filtro_prueba),
            parametros)
        con_cie10 = True
    except Exception as e:
        # La columna puede no existir si aún no se ejecutó la migración.
        if "codigo_cie10" not in str(e).lower():
            raise
        logger.warning("Tratamiento DB | falta codigo_cie10; ejecuta migracion_cie10.py")
        filas = await _consultar(
            SQL_ENFERMEDADES_SIN_CIE10.format(
                marcadores=marcadores, filtro_prueba=filtro_prueba),
            parametros)
        con_cie10 = False

    enfermedades = []
    for fila in filas:
        if con_cie10:
            eid, nombre, descripcion, codigo, puntuacion, coincidencias, sintomas = fila[:7]
        else:
            eid, nombre, descripcion, puntuacion, coincidencias, sintomas = fila[:6]
            codigo = None
        enfermedades.append({
            "id": _entero(eid),
            "nombre": _texto(nombre),
            "descripcion": _texto(descripcion),
            "codigo_cie10": _texto(codigo) or None,
            "puntuacion": float(puntuacion or 0),
            "coincidencias": _entero(coincidencias),
            "sintomas": [s.strip() for s in _texto(sintomas).split(" | ") if s.strip()],
        })
    logger.info("Tratamiento DB | enfermedades=%d | sintomas_consultados=%d",
                len(enfermedades), len(ids))
    return enfermedades


async def buscar_tratamientos(enfermedad_ids) -> dict:
    """
    Devuelve {enfermedad_id: [tratamientos]} con sus productos ordenados por
    `tratamiento_productos.orden`. Solo incluye productos existentes.
    """
    ids = _ids_unicos(enfermedad_ids)
    if not ids:
        return {}

    filtro_prueba, parametros_prueba = _filtro_prueba_productos()
    filas = await _consultar(
        SQL_TRATAMIENTOS.format(marcadores=_marcadores(len(ids)),
                                filtro_prueba=filtro_prueba),
        parametros_prueba + list(ids))

    por_enfermedad = {eid: [] for eid in ids}
    tratamientos = {}
    total_productos = 0

    for fila in filas:
        t_id = _entero(fila[0])
        e_id = _entero(fila[1])
        if t_id not in tratamientos:
            tratamiento = {
                "id": t_id,
                "enfermedad_id": e_id,
                "nombre": _texto(fila[2]),
                "descripcion": _texto(fila[3]),
                "tipo": _texto(fila[4]) or None,
                "duracion_dias": _entero(fila[5]) or None,
                "productos": [],
            }
            tratamientos[t_id] = tratamiento
            por_enfermedad.setdefault(e_id, []).append(tratamiento)

        # LEFT JOIN: un tratamiento sin productos devuelve tp_id y producto_id NULL.
        if fila[6] is None or fila[11] is None:
            continue

        stock = _entero(fila[25])
        if _entero(fila[11]) in PRODUCTOS_BLOQUEADOS:
            continue
        producto = {
            "id": _entero(fila[11]),
            "nombre": _texto(fila[12]) or "Producto sin nombre",
            "marca": _texto(fila[13]),
            "descripcion": _texto(fila[14]),
            "precio": _precio(fila[15]),
            "enlace": _enlace(fila[16]),
            "para_que_sirve": _texto(fila[17]),
            "como_tomar": _texto(fila[18]),
            "dosis_producto": _texto(fila[19]),
            "via_administracion": _texto(fila[20]),
            "edad_recomendada": _texto(fila[21]),
            "contraindicaciones": _texto(fila[22]),
            "advertencias": _texto(fila[23]),
            "recomendaciones": _texto(fila[24]),
            "stock": stock,
            "oculto": _entero(fila[26]),
            "disponible": stock > 0,
            "dosis": _texto(fila[7]),
            "frecuencia": _texto(fila[8]),
            "duracion_dias": _entero(fila[9]) or None,
            "orden": _entero(fila[10]),
        }
        tratamientos[t_id]["productos"].append(producto)
        total_productos += 1

    logger.info("Tratamiento DB | tratamientos=%d | productos=%d",
                len(tratamientos), total_productos)
    return por_enfermedad


async def buscar_precauciones(enfermedad_ids) -> dict:
    """Devuelve {enfermedad_id: [precauciones]} en el orden de la tabla."""
    ids = _ids_unicos(enfermedad_ids)
    if not ids:
        return {}

    filas = await _consultar(
        SQL_PRECAUCIONES.format(marcadores=_marcadores(len(ids))), list(ids))
    por_enfermedad = {eid: [] for eid in ids}
    for fila in filas:
        eid = _entero(fila[0])
        precaucion = _texto(fila[1])
        if eid in por_enfermedad and precaucion:
            por_enfermedad[eid].append(precaucion)
    logger.info("Tratamiento DB | precauciones=%d",
                sum(len(v) for v in por_enfermedad.values()))
    return por_enfermedad
