"""
sintomas.py — Reconocimiento de síntomas para el historial clínico.

Responsabilidad: reconocer en el texto libre del cliente los síntomas
registrados en las tablas existentes de Turso:

- `enf_sintomas(id, nombre, peso)`
- `enf_sintoma_alias(id, sintoma_id, alias)`

Solo se ejecutan consultas SELECT. El texto del cliente NUNCA se guarda en la
base de datos (LOPDP); esta capa solo devuelve los síntomas reconocidos para
que `historial.py` los persista en la sesión de Flask.

Estrategia de reconocimiento (sin LLM, para no gastar cuota y ser determinista):
1. Se normaliza el texto (minúsculas, sin tildes, sin puntuación).
2. Se buscan coincidencias de frase completa contra nombres y alias.
3. Si una alias coincide con el nombre de otro síntoma, se descarta el alias
   ambiguo: la tabla tiene entradas cruzadas (p. ej. "dolor de cabeza" apunta a
   "náuseas"); el nombre exacto manda.
4. Si no hay frase completa, se buscan palabras significativas del texto dentro
   de los NOMBRES de síntomas (no de los alias, que son más ruidosos).
5. Se conservan las coincidencias más específicas y se descartan las frases
   contenidas en otra más larga ("dolor" dentro de "dolor de cabeza").
"""
import asyncio
import logging
import re
import time
import unicodedata

import libsql_client

from core.config import TURSO_URL, TURSO_TOKEN

logger = logging.getLogger("salus.historial.sintomas")

# Solo lectura: no se crean ni modifican tablas.
SQL_SINTOMAS = """
SELECT s.id, s.nombre, s.peso, a.alias
FROM enf_sintomas AS s
LEFT JOIN enf_sintoma_alias AS a ON a.sintoma_id = s.id
ORDER BY s.peso DESC, s.nombre ASC
"""

# El catálogo de síntomas cambia poco: se cachea una hora por proceso.
_TTL_CACHE = 3600
_MAX_RESULTADOS = 5
_MAX_RESULTADOS_PALABRAS = 3

_cache = {"filas": None, "expira": 0.0}

_RE_TOKEN = re.compile(r"[a-z0-9]+")

# Palabras que no aportan al fallback por palabras. Incluye términos genéricos
# de dolor/malestar: si no, "dolor" haría coincidir casi toda la tabla.
_PALABRAS_IGNORADAS = {
    "para", "como", "desde", "hace", "tengo", "estoy", "siento", "mucho",
    "mucha", "poco", "poca", "leve", "fuerte", "bastante", "tambien",
    "siempre", "nunca", "todo", "toda", "unos", "unas", "con", "sin", "por",
    "que", "los", "las", "una", "uno", "del", "mas", "muy", "sea", "sido",
    "dolor", "dolores", "molestia", "molestias", "sintoma", "sintomas",
    "malestar", "enfermedad", "enfermedades", "medicamento", "medicamentos",
    "cuerpo", "zona", "parte", "general", "generalizado", "persistente",
    "constante", "intenso", "intensa", "severo", "severa", "frecuente",
    "anos", "anios", "edad", "toma", "tomo", "veces", "dias", "semanas",
}

# Expansiones coloquiales mínimas: convierten frases frecuentes al término que
# sí existe en las tablas. No inventan síntomas: solo normalizan la forma de
# preguntar. La coincidencia final siempre se valida contra Turso.
_EXPANSIONES = (
    (re.compile(r"\bme duele(?:n)? (?:la|el|los|las) cabeza\b"), " dolor de cabeza "),
    (re.compile(r"\bme duele(?:n)? (?:la|el|los|las) (?:estomago|barriga)\b"),
     " dolor abdominal "),
    (re.compile(r"\bme duele(?:n)? (?:la|el|los|las) garganta\b"), " dolor de garganta "),
    (re.compile(r"\bno puedo dormir\b|\bno duermo\b|\bno concilio el sueno\b"),
     " insomnio "),
    (re.compile(r"\bme falta el aire\b|\bno puedo respirar\b"),
     " dificultad para respirar "),
)


def normalizar(texto: str) -> str:
    """Minúsculas, sin tildes/ñ, sin puntuación y con espacios simples."""
    plano = "".join(
        c for c in unicodedata.normalize("NFKD", str(texto or ""))
        if not unicodedata.combining(c)
    ).lower()
    plano = re.sub(r"[^a-z0-9]+", " ", plano)
    return re.sub(r"\s+", " ", plano).strip()


def _aplicar_expansiones(texto_normalizado: str) -> str:
    for patron, reemplazo in _EXPANSIONES:
        texto_normalizado = patron.sub(reemplazo, texto_normalizado)
    return re.sub(r"\s+", " ", texto_normalizado).strip()


def _contiene_frase(texto: str, frase: str) -> bool:
    """Coincidencia de frase completa (con límites de palabra)."""
    if not frase:
        return False
    return f" {frase} " in f" {texto} "


async def _consultar() -> list:
    async with libsql_client.create_client(url=TURSO_URL, auth_token=TURSO_TOKEN) as db:
        resultado = await db.execute(SQL_SINTOMAS)
        return [tuple(fila) for fila in resultado.rows]


def _filas() -> list:
    """Devuelve las filas de síntomas/alias, con caché en memoria."""
    ahora = time.monotonic()
    if _cache["filas"] is not None and _cache["expira"] > ahora:
        return _cache["filas"]

    try:
        filas = asyncio.run(_consultar())
    except Exception as e:
        # La conversación no se cae si Turso no responde: se sigue sin
        # reconocimiento y el texto original queda guardado en la sesión.
        logger.warning("Síntomas | no se pudo consultar Turso: %s", e)
        return _cache["filas"] or []

    _cache["filas"] = filas
    _cache["expira"] = ahora + _TTL_CACHE
    logger.info("Síntomas | tablas cargadas | filas=%d", len(filas))
    return filas


def limpiar_cache() -> None:
    """Vacía el caché (tests y cambios en caliente del catálogo)."""
    _cache["filas"] = None
    _cache["expira"] = 0.0


def _agrupar(filas: list) -> list:
    """Agrupa las filas planas (síntoma + alias) por síntoma."""
    sintomas = {}
    for fila in filas:
        try:
            sid = int(fila[0])
            nombre = str(fila[1] or "").strip()
            peso = float(fila[2] if fila[2] is not None else 1)
            alias = str(fila[3] or "").strip()
        except (IndexError, TypeError, ValueError):
            continue
        if not nombre:
            continue
        item = sintomas.setdefault(sid, {
            "id": sid, "nombre": nombre, "peso": peso, "alias": set(),
        })
        if alias:
            item["alias"].add(alias)
    return list(sintomas.values())


def _resultado(sintoma: dict, coincidencia: str) -> dict:
    return {
        "id": sintoma["id"],
        "nombre": sintoma["nombre"],
        "peso": sintoma["peso"],
        "coincidencia": coincidencia,
    }


def _por_frases(texto: str, sintomas: list) -> list:
    """Coincidencias de nombre o alias completo, de la más específica a la menos."""
    nombres = {normalizar(s["nombre"]): s for s in sintomas}
    candidatos = []

    for sintoma in sintomas:
        nombre_n = normalizar(sintoma["nombre"])
        if _contiene_frase(texto, nombre_n):
            candidatos.append((200 + len(nombre_n), nombre_n, sintoma))

        for alias in sintoma["alias"]:
            alias_n = normalizar(alias)
            if len(alias_n) < 3:
                continue
            # Alias que en realidad es el nombre de otro síntoma: no lo asignes
            # a este registro cruzado.
            if alias_n in nombres and nombres[alias_n]["id"] != sintoma["id"]:
                continue
            if _contiene_frase(texto, alias_n):
                candidatos.append((100 + len(alias_n), alias_n, sintoma))

    # Frases más largas primero; una frase contenida en otra más específica se
    # descarta ("dolor" dentro de "dolor de cabeza").
    candidatos.sort(key=lambda c: (-len(c[1]), -c[0], -c[2]["peso"]))
    elegidos = []
    frases = []
    vistos = set()
    for _, frase, sintoma in candidatos:
        if sintoma["id"] in vistos:
            continue
        if any(_contiene_frase(f, frase) for f in frases):
            continue
        elegidos.append(_resultado(sintoma, frase))
        frases.append(frase)
        vistos.add(sintoma["id"])
        if len(elegidos) >= _MAX_RESULTADOS:
            break
    return elegidos


def _por_palabras(texto: str, sintomas: list) -> list:
    """Fallback conservador: palabras del texto dentro del NOMBRE del síntoma."""
    tokens = {
        t for t in _RE_TOKEN.findall(texto)
        if len(t) >= 3 and t not in _PALABRAS_IGNORADAS and not t.isdigit()
    }
    if not tokens:
        return []

    puntajes = []
    for sintoma in sintomas:
        nombre_n = normalizar(sintoma["nombre"])
        for token in tokens:
            if not _contiene_frase(nombre_n, token):
                continue
            puntaje = 50 + len(token) * 2 + sintoma["peso"]
            puntajes.append((puntaje, token, sintoma))

    puntajes.sort(key=lambda p: (-p[0], -p[2]["peso"], p[2]["nombre"]))
    elegidos = []
    vistos = set()
    for _, token, sintoma in puntajes:
        if sintoma["id"] in vistos:
            continue
        elegidos.append(_resultado(sintoma, token))
        vistos.add(sintoma["id"])
        if len(elegidos) >= _MAX_RESULTADOS_PALABRAS:
            break
    return elegidos


def reconocer_sintomas(texto: str) -> list:
    """
    Devuelve los síntomas reconocidos en `texto` según `enf_sintomas` y
    `enf_sintoma_alias`. Contrato: [{id, nombre, peso, coincidencia}].
    Ante cualquier fallo de Turso devuelve [] y el llamador conserva el texto.
    """
    texto_n = normalizar(texto)
    if not texto_n:
        return []
    texto_n = _aplicar_expansiones(texto_n)

    sintomas = _agrupar(_filas())
    if not sintomas:
        return []

    encontrados = _por_frases(texto_n, sintomas)
    if encontrados:
        logger.info("Síntomas | reconocidos=%d | metodo=frase", len(encontrados))
        return encontrados

    encontrados = _por_palabras(texto_n, sintomas)
    logger.info("Síntomas | reconocidos=%d | metodo=palabra", len(encontrados))
    return encontrados
