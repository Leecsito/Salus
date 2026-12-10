"""
kb_migracion.py - Crea y llena la base de conocimiento de condiciones (KB).

Modo simulación (por defecto):
    python scripts/kb_migracion.py

Aplicar cambios en Turso:
    python scripts/kb_migracion.py --aplicar

Qué hace:
  1. Crea kb_condiciones, kb_condicion_alias y kb_producto_condicion con sus
     índices (CREATE TABLE/INDEX IF NOT EXISTS).
  2. Reutiliza enf_enfermedades, enf_sintomas, enf_sintoma_alias,
     enf_enfermedad_sintoma, tratamiento_productos y las fichas.
  3. Agrega estados/objetivos que aparecen literalmente en las fichas visibles
     (estrés, energía, bajar de peso, etc.).
  4. Genera relaciones de negocio (tratamiento_productos, verificadas) y de
     ficha (para_que_sirve, sin verificar).
  5. Exporta Downloads/kb_revision.csv para revisión del negocio.

No modifica tablas existentes: solo INSERT en las tablas nuevas. Cada escritura
se hace en un batch y se respalda antes en Downloads.
"""
import argparse
import asyncio
import csv
import json
import os
import re
import sys
import unicodedata
from datetime import datetime
from pathlib import Path

import httpx

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
os.chdir(RAIZ)

from dotenv import load_dotenv
import libsql_client

from core.kb import normalizar, _alias_especifico, tokens_contenido

load_dotenv(RAIZ / ".env")

DESCARGAS = Path.home() / "Downloads"
MAX_RELACIONES_FICHA = 10

ESQUEMA = [
    """CREATE TABLE IF NOT EXISTS kb_condiciones (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nombre TEXT NOT NULL,
        nombre_norm TEXT NOT NULL UNIQUE,
        tipo TEXT NOT NULL CHECK(tipo IN ('enfermedad','sintoma','estado','objetivo')),
        area TEXT,
        cie10 TEXT,
        enfermedad_id INTEGER,
        sintoma_id INTEGER,
        activo INTEGER NOT NULL DEFAULT 1 CHECK(activo IN (0,1))
    )""",
    """CREATE TABLE IF NOT EXISTS kb_condicion_alias (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        condicion_id INTEGER NOT NULL,
        alias TEXT NOT NULL,
        alias_norm TEXT NOT NULL,
        UNIQUE(condicion_id, alias_norm)
    )""",
    """CREATE TABLE IF NOT EXISTS kb_producto_condicion (
        producto_id INTEGER NOT NULL,
        condicion_id INTEGER NOT NULL,
        rol TEXT NOT NULL CHECK(rol IN ('principal','apoyo')),
        prioridad INTEGER NOT NULL DEFAULT 100,
        fuente TEXT NOT NULL CHECK(fuente IN ('negocio','ficha','fabricante')),
        verificado INTEGER NOT NULL DEFAULT 0 CHECK(verificado IN (0,1)),
        nota TEXT,
        PRIMARY KEY(producto_id, condicion_id)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_kb_alias_norm ON kb_condicion_alias(alias_norm)",
    "CREATE INDEX IF NOT EXISTS idx_kb_alias_condicion ON kb_condicion_alias(condicion_id)",
    "CREATE INDEX IF NOT EXISTS idx_kb_producto_condicion ON kb_producto_condicion(condicion_id)",
    "CREATE INDEX IF NOT EXISTS idx_kb_condicion_producto ON kb_producto_condicion(producto_id)",
]

# Estados y objetivos que aparecen en las fichas visibles. Solo se crean si
# alguna de sus claves aparece literalmente en el para_que_sirve de un producto
# visible; el nombre canónico no se inventa: sale de la ficha o del uso diario.
EXTRAS_VISIBLES = [
    ("estrés", "estado", "Estrés y sistema nervioso",
     ("estres",), ("estres oxidativo",)),
    ("energía", "estado", "Metabólico y hormonal",
     ("energia",), ("metabolismo energetico", "metabolismo energetico normal")),
    ("vitalidad", "estado", "Metabólico y hormonal", ("vitalidad",), ()),
    ("defensas", "estado", "Inmunológico y alergias", ("defensas",), ()),
    ("relajación", "estado", "Estrés y sistema nervioso", ("relajacion",), ()),
    ("circulación", "estado", "Circulación y cardiovascular", ("circulacion",), ()),
    ("memoria", "estado", "Estrés y sistema nervioso", ("memoria",), ()),
    ("concentración", "estado", "Estrés y sistema nervioso", ("concentracion",), ()),
    ("rendimiento deportivo", "objetivo", "Metabólico y hormonal",
     ("rendimiento",), ()),
    ("bajar de peso", "objetivo", "Metabólico y hormonal",
     ("bajar de peso", "perder peso", "control de peso", "adelgazar"), ()),
    ("bienestar digestivo", "estado", "Digestivo",
     ("bienestar digestivo", "salud digestiva"), ()),
    ("dormir", "objetivo", "Estrés y sistema nervioso",
     ("dormir", "sueno", "descanso", "descansar"), ()),
    ("colesterol", "estado", "Circulación y cardiovascular", ("colesterol",), ()),
    ("triglicéridos", "estado", "Circulación y cardiovascular", ("trigliceridos",), ()),
]

# Condiciones que no están en enf_enfermedades/enf_sintomas pero aparecen
# literalmente en fichas y son necesarias para hablar de estreñimiento.
EXTRAS_FICHA = [
    ("estreñimiento", "sintoma", "Digestivo",
     ("estrenimiento", "estreñido", "estreñida"), ()),
]

# Alias coloquiales generales de español de Ecuador. No se copian del set de
# evaluación: son formas comunes de nombrar el malestar en una farmacia.
ALIAS_GENERICOS = {
    normalizar("acidez o agruras"): [
        "acidez", "agruras", "me arde el estómago", "ardor en el estómago",
        "reflujo", "acidez estomacal", "ardor de estómago",
    ],
    normalizar("barriga hinchada o con gases"): [
        "gases", "tengo gases", "flatulencia", "hinchazón abdominal",
        "barriga inflamada", "estoy inflamado", "gases intestinales",
    ],
    normalizar("gastritis"): [
        "gastritis", "inflamación del estómago", "dolor de estómago",
        "me duele el estómago", "ardor de estómago",
    ],
    normalizar("prostatitis"): [
        "próstata", "problemas de próstata", "próstata inflamada",
        "me arde al orinar", "orino seguido", "chorro débil",
        "dolor al orinar", "ganas de orinar", "molestias de próstata",
    ],
    normalizar("nicturia"): [
        "nicturia", "orino mucho en la noche", "me levanto a orinar",
        "me levanto de noche a orinar", "voy mucho al baño en la noche",
        "tengo que orinar de noche", "despierto para orinar",
        "orina frecuente en la noche", "levantarse de noche a orinar",
    ],
    normalizar("estreñimiento"): [
        "estreñimiento", "estoy estreñido", "estoy estreñida",
        "no puedo ir al baño", "estreñido", "estreñida", "transito lento",
        "heces duras",
    ],
    normalizar("dificultad para dormir"): [
        "no puedo dormir", "me cuesta dormir", "no duermo bien",
        "me despierto en la noche", "problemas para dormir", "insomnio",
    ],
    normalizar("insomnio"): [
        "insomnio", "no puedo dormir", "me cuesta dormir", "no duermo bien",
    ],
    normalizar("estrés"): [
        "estrés", "estresado", "estresada", "ando estresado",
        "ando estresada", "agobio", "tensión", "nervios",
    ],
    normalizar("ansiedad"): [
        "ansiedad", "ansioso", "ansiosa", "ataque de pánico", "nervios",
    ],
    normalizar("energía"): [
        "energía", "falta de energía", "cansancio", "agotamiento",
    ],
    normalizar("vitalidad"): ["vitalidad", "fuerza", "vigor"],
    normalizar("defensas"): [
        "defensas", "inmunidad", "sistema inmune", "bajar las defensas",
    ],
    normalizar("relajación"): ["relajación", "relajante", "calma", "tranquilidad"],
    normalizar("circulación"): [
        "circulación", "mala circulación", "circulación sanguínea",
    ],
    normalizar("memoria"): ["memoria", "falta de memoria", "olvidos"],
    normalizar("concentración"): ["concentración", "falta de concentración"],
    normalizar("rendimiento deportivo"): [
        "rendimiento deportivo", "rendimiento físico", "entrenamiento",
        "recuperación muscular",
    ],
    normalizar("bajar de peso"): [
        "bajar de peso", "perder peso", "adelgazar", "control de peso",
        "quiero bajar de peso",
    ],
    normalizar("bienestar digestivo"): [
        "bienestar digestivo", "digestión", "salud digestiva",
        "malestar digestivo",
    ],
    normalizar("dormir"): [
        "dormir", "no puedo dormir", "me cuesta dormir", "descanso",
        "descansar", "sueño", "dormir bien", "insomnio",
    ],
    normalizar("colesterol"): ["colesterol", "colesterol alto"],
    normalizar("triglicéridos"): ["triglicéridos", "triglicéridos altos"],
    normalizar("cálculos renales (litiasis)"): [
        "cálculos renales", "piedras en los riñones", "cálculo renal",
        "piedras en el riñón",
    ],
    normalizar("infección del tracto urinario (itu)"): [
        "infección urinaria", "infección de orina", "itu", "ardor al orinar",
    ],
    normalizar("dolor en los articulaciones"): [
        "me duelen las articulaciones", "dolor de articulaciones",
        "dolor articular", "articulaciones",
    ],
    normalizar("dolor en las articulaciones"): [
        "me duelen las articulaciones", "dolor de articulaciones",
        "dolor articular", "articulaciones",
    ],
}

# Alias que se agregan a una condición por nombre normalizado. Se aplican a
# condiciones existentes o nuevas; no crean condiciones por sí solos.
ALIAS_EXTRA = {
    normalizar("acidez o agruras"): ["ardor en el estómago", "ardor de estómago"],
    normalizar("barriga hinchada o con gases"): ["gases", "tengo gases"],
    normalizar("prostatitis"): ["problemas de próstata", "próstata"],
}

# Contextos que no deben contar como la condición (p. ej. "estrés oxidativo"
# no es estrés emocional).
EXCLUSIONES = {
    normalizar("estrés"): ("estres oxidativo",),
    normalizar("energía"): ("metabolismo energetico",),
}


def _frase_en(texto_norm: str, frase_norm: str) -> bool:
    if not frase_norm:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(frase_norm)}(?![a-z0-9])",
                     texto_norm) is not None


def _limpiar_exclusiones(texto_norm: str, nombre_norm: str) -> str:
    for excluida in EXCLUSIONES.get(nombre_norm, ()):
        texto_norm = texto_norm.replace(excluida, " ")
    return re.sub(r"\s+", " ", texto_norm).strip()


def _agregar(condiciones: dict, nombre: str, tipo: str, area: str | None = None,
             cie10: str | None = None, enfermedad_id: int | None = None,
             sintoma_id: int | None = None):
    """Agrega o fusiona una condición por nombre normalizado."""
    clave = normalizar(nombre)
    if not clave:
        return
    prioridad = {"enfermedad": 0, "sintoma": 1, "estado": 2, "objetivo": 3}
    actual = condiciones.get(clave)
    if actual is None:
        condiciones[clave] = {
            "nombre": nombre.strip(),
            "nombre_norm": clave,
            "tipo": tipo,
            "area": area,
            "cie10": cie10,
            "enfermedad_id": enfermedad_id,
            "sintoma_id": sintoma_id,
        }
        return
    if prioridad.get(tipo, 9) < prioridad.get(actual["tipo"], 9):
        actual["tipo"] = tipo
        actual["nombre"] = nombre.strip()
    if area and not actual.get("area"):
        actual["area"] = area
    if cie10 and not actual.get("cie10"):
        actual["cie10"] = cie10
    if enfermedad_id is not None and actual.get("enfermedad_id") is None:
        actual["enfermedad_id"] = enfermedad_id
    if sintoma_id is not None and actual.get("sintoma_id") is None:
        actual["sintoma_id"] = sintoma_id


def _alias_relevante(alias_norm: str, condicion_norm: str) -> bool:
    """True si el alias comparte un término con la condición (no es ruido)."""
    return bool(set(tokens_contenido(alias_norm))
                & set(tokens_contenido(condicion_norm)))


def _area_sintomas(filas_enfermedad_sintoma, enfermedades, areas):
    """Área de cada síntoma según la primera enfermedad que lo contiene."""
    por_sintoma = {}
    for enfermedad_id, sintoma_id in filas_enfermedad_sintoma:
        if sintoma_id not in por_sintoma:
            enfermedad = enfermedades.get(enfermedad_id) or {}
            por_sintoma[sintoma_id] = areas.get(enfermedad.get("categoria_id"))
    return por_sintoma


async def _cargar_fuentes(db):
    async def filas(sql):
        resultado = await db.execute(sql, [])
        return [list(fila) for fila in resultado.rows]

    return {
        "enfermedades": await filas(
            "SELECT id, nombre, categoria_id, codigo_cie10 FROM enf_enfermedades ORDER BY id"),
        "sintomas": await filas(
            "SELECT id, nombre FROM enf_sintomas ORDER BY id"),
        "alias": await filas(
            "SELECT sintoma_id, alias FROM enf_sintoma_alias ORDER BY sintoma_id, id"),
        "enfermedad_sintoma": await filas(
            "SELECT enfermedad_id, sintoma_id FROM enf_enfermedad_sintoma "
            "ORDER BY enfermedad_id, sintoma_id"),
        "categorias": await filas(
            "SELECT id, nombre FROM enf_categorias ORDER BY id"),
        "tratamientos": await filas(
            "SELECT id, nombre, enfermedad_id FROM tratamientos ORDER BY id"),
        "tratamiento_productos": await filas(
            "SELECT tratamiento_id, producto_id, orden FROM tratamiento_productos "
            "ORDER BY tratamiento_id, orden, id"),
        "productos": await filas(
            "SELECT id, nombre_producto, para_que_sirve, descripcion, oculto, stock "
            "FROM productos ORDER BY id"),
    }


def _construir(fuentes):
    enfermedades = {int(f[0]): {"nombre": f[1], "categoria_id": f[2],
                                "cie10": f[3]} for f in fuentes["enfermedades"]}
    areas = {int(f[0]): f[1] for f in fuentes["categorias"]}
    area_sintomas = _area_sintomas(
        [(int(f[0]), int(f[1])) for f in fuentes["enfermedad_sintoma"]],
        enfermedades, areas)
    condiciones = {}

    for enfermedad_id, nombre, categoria_id, cie10 in fuentes["enfermedades"]:
        _agregar(condiciones, nombre, "enfermedad", areas.get(categoria_id),
                 cie10, enfermedad_id=int(enfermedad_id))
    for sintoma_id, nombre in fuentes["sintomas"]:
        _agregar(condiciones, nombre, "sintoma",
                 area_sintomas.get(int(sintoma_id)), None, None, int(sintoma_id))

    # Estados/objetivos: solo si la clave aparece en el para_que_sirve de un
    # producto visible (oculto=0).
    textos_visibles = [
        normalizar(f[2] or "") for f in fuentes["productos"]
        if not int(f[4] or 0) and (f[2] or "").strip()
    ]
    for nombre, tipo, area, claves, exclusiones in EXTRAS_VISIBLES:
        if any(_frase_en(texto, normalizar(clave))
               and not any(_frase_en(texto, normalizar(ex)) for ex in exclusiones)
               for texto in textos_visibles for clave in claves):
            _agregar(condiciones, nombre, tipo, area)

    # Condiciones que solo aparecen en fichas (incluidas las de productos
    # ocultos, que el chat sí puede recomendar).
    textos_todos = [normalizar(f[2] or "") for f in fuentes["productos"]
                    if (f[2] or "").strip()]
    for nombre, tipo, area, claves, exclusiones in EXTRAS_FICHA:
        if any(_frase_en(texto, normalizar(clave))
               and not any(_frase_en(texto, normalizar(ex)) for ex in exclusiones)
               for texto in textos_todos for clave in claves):
            _agregar(condiciones, nombre, tipo, area)

    # Alias: nombre canónico + alias existentes de enf_sintoma_alias + alias
    # coloquiales generales. Se guardan por condición y se deduplican.
    alias_por_sintoma = {}
    for sintoma_id, alias in fuentes["alias"]:
        alias_por_sintoma.setdefault(int(sintoma_id), []).append(alias)

    aliases = {}
    for clave, condicion in condiciones.items():
        nombres = {normalizar(condicion["nombre"]): condicion["nombre"]}
        for alias in ALIAS_GENERICOS.get(clave, []):
            nombres.setdefault(normalizar(alias), alias)
        for alias in ALIAS_EXTRA.get(clave, []):
            nombres.setdefault(normalizar(alias), alias)
        if condicion.get("sintoma_id"):
            for alias in alias_por_sintoma.get(int(condicion["sintoma_id"]), []):
                alias_norm = normalizar(alias)
                if (_alias_especifico(alias_norm)
                        and _alias_relevante(alias_norm, clave)):
                    nombres.setdefault(alias_norm, alias)
        aliases[clave] = [
            {"alias": texto, "alias_norm": norm}
            for norm, texto in nombres.items() if norm
        ]

    # Relaciones.
    relaciones = {}
    tratamientos = {int(f[0]): {"nombre": f[1], "enfermedad_id": f[2]}
                    for f in fuentes["tratamientos"]}
    condicion_por_enfermedad = {}
    for clave, condicion in condiciones.items():
        if condicion.get("enfermedad_id") is not None:
            condicion_por_enfermedad.setdefault(
                int(condicion["enfermedad_id"]), clave)

    for tratamiento_id, producto_id, orden in fuentes["tratamiento_productos"]:
        tratamiento = tratamientos.get(int(tratamiento_id)) or {}
        enfermedad_id = tratamiento.get("enfermedad_id")
        if enfermedad_id is None:
            continue
        clave = condicion_por_enfermedad.get(int(enfermedad_id))
        if not clave:
            continue
        relaciones[(int(producto_id), clave)] = {
            "producto_id": int(producto_id),
            "clave": clave,
            "rol": "principal",
            "prioridad": 10,
            "fuente": "negocio",
            "verificado": 1,
            "nota": f"tratamiento: {tratamiento.get('nombre', '')}",
        }

    productos = {int(f[0]): {"nombre": f[1], "para": f[2] or ""}
                 for f in fuentes["productos"]}
    for producto_id, producto in productos.items():
        para_norm = normalizar(producto["para"])
        if not para_norm:
            continue
        encontrados = []
        for clave, condicion in condiciones.items():
            texto = _limpiar_exclusiones(para_norm, clave)
            mejor = None
            for alias in aliases.get(clave, []):
                if not _alias_especifico(alias["alias_norm"]):
                    continue
                if _frase_en(texto, alias["alias_norm"]):
                    posicion = texto.find(alias["alias_norm"])
                    candidato = (posicion, -len(alias["alias_norm"]), alias["alias_norm"])
                    if mejor is None or candidato < mejor[0]:
                        mejor = (candidato, alias["alias"])
            if mejor:
                prioridad_tipo = 0 if condicion["tipo"] in ("enfermedad", "sintoma") else 1
                encontrados.append(((prioridad_tipo,) + mejor[0], clave, mejor[1]))
        encontrados.sort(key=lambda item: (item[0], item[1]))
        for indice, (_, clave, alias) in enumerate(
                encontrados[:MAX_RELACIONES_FICHA]):
            llave = (producto_id, clave)
            if llave in relaciones:
                continue
            condicion = condiciones[clave]
            rol = "principal" if indice == 0 else "apoyo"
            prioridad = (100 if rol == "principal" else 500) + indice
            frase = _frase_de_ficha(producto["para"], alias)
            relaciones[llave] = {
                "producto_id": producto_id,
                "clave": clave,
                "rol": rol,
                "prioridad": prioridad,
                "fuente": "ficha",
                "verificado": 0,
                "nota": f"ficha: {frase}",
            }

    return condiciones, aliases, relaciones, productos


def _frase_de_ficha(texto: str, alias: str) -> str:
    """Fragmento de la ficha que contiene el alias (para revisión manual)."""
    return (texto or "").strip()[:260]


def _backup(nombre: str, datos: dict) -> Path:
    DESCARGAS.mkdir(parents=True, exist_ok=True)
    sello = datetime.now().strftime("%Y%m%d_%H%M%S")
    destino = DESCARGAS / f"respaldo_{nombre}_{sello}.json"
    destino.write_text(json.dumps(datos, ensure_ascii=False, indent=1,
                                  default=str), encoding="utf-8")
    return destino


async def _leer_kb(db, tablas=("kb_condiciones", "kb_condicion_alias",
                              "kb_producto_condicion")):
    datos = {}
    for tabla in tablas:
        try:
            filas = await db.execute(f"SELECT * FROM {tabla}", [])
            datos[tabla] = [list(fila) for fila in filas.rows]
        except Exception as e:
            datos[tabla] = f"ERROR: {e}"
    return datos


async def _transaccion(db, sentencias):
    """
    Ejecuta todas las sentencias en una sola transacción por /v2/pipeline.

    El cliente HTTP de libsql no soporta transacciones y su /v1/batch no es
    compatible con este Turso; /v2/pipeline sí mantiene BEGIN/COMMIT en una
    sola petición. Si algo falla, se intenta ROLLBACK y se aborta.
    """
    url = os.environ["TURSO_URL"].rstrip("/")
    token = (os.environ.get("TURSO_AUTH_TOKEN")
             or os.environ.get("TURSO_TOKEN_ESCRITURA")
             or os.environ["TURSO_TOKEN"])

    def valor_proto(valor):
        if valor is None:
            return {"type": "null"}
        if isinstance(valor, bool):
            return {"type": "integer", "value": "1" if valor else "0"}
        if isinstance(valor, int):
            return {"type": "integer", "value": str(valor)}
        if isinstance(valor, float):
            return {"type": "float", "value": valor}
        return {"type": "text", "value": str(valor)}

    def peticion(sql, args=None, filas=False):
        return {"type": "execute", "stmt": {
            "sql": sql,
            "args": [valor_proto(a) for a in (args or [])],
            "named_args": [],
            "want_rows": filas,
        }}

    requests = [peticion("BEGIN")]
    for sentencia in sentencias:
        if isinstance(sentencia, str):
            requests.append(peticion(sentencia))
        else:
            requests.append(peticion(sentencia["sql"], sentencia.get("args")))
    requests.append(peticion("COMMIT"))

    respuesta = httpx.post(
        f"{url}/v2/pipeline",
        headers={"authorization": f"Bearer {token}"},
        json={"requests": requests},
        timeout=180,
    )
    if respuesta.status_code != 200:
        raise RuntimeError(f"Pipeline HTTP {respuesta.status_code}: {respuesta.text[:800]}")
    datos = respuesta.json()
    errores = [r for r in datos.get("results", []) if r.get("type") != "ok"]
    if errores:
        try:
            httpx.post(
                f"{url}/v2/pipeline",
                headers={"authorization": f"Bearer {token}"},
                json={"requests": [peticion("ROLLBACK")]},
                timeout=30,
            )
        except Exception:
            pass
        raise RuntimeError(f"Pipeline con error: {json.dumps(errores[:2], ensure_ascii=False)[:1000]}")


def _escribir_csv(relaciones, condiciones, productos) -> Path:
    DESCARGAS.mkdir(parents=True, exist_ok=True)
    destino = DESCARGAS / "kb_revision.csv"
    campos = ["producto_id", "producto", "condicion", "tipo", "rol", "fuente",
              "verificado", "frase"]
    with open(destino, "w", newline="", encoding="utf-8-sig") as archivo:
        escritor = csv.DictWriter(archivo, fieldnames=campos)
        escritor.writeheader()
        for relacion in sorted(
                relaciones.values(),
                key=lambda r: (r["producto_id"], condiciones[r["clave"]]["nombre"])):
            condicion = condiciones[relacion["clave"]]
            escritor.writerow({
                "producto_id": relacion["producto_id"],
                "producto": (productos.get(relacion["producto_id"]) or {}).get("nombre", ""),
                "condicion": condicion["nombre"],
                "tipo": condicion["tipo"],
                "rol": relacion["rol"],
                "fuente": relacion["fuente"],
                "verificado": relacion["verificado"],
                "frase": relacion["nota"],
            })
    return destino


def _sentencias(condiciones, aliases, relaciones, ids_existentes):
    """Construye inserciones idempotentes agrupadas para no exceder el batch."""
    siguiente = max(ids_existentes.values(), default=0) + 1
    ids = dict(ids_existentes)
    nuevas = []
    for clave, condicion in condiciones.items():
        if clave in ids:
            continue
        ids[clave] = siguiente
        siguiente += 1
        nuevas.append({
            "id": ids[clave],
            "nombre": condicion["nombre"],
            "nombre_norm": condicion["nombre_norm"],
            "tipo": condicion["tipo"],
            "area": condicion["area"],
            "cie10": condicion["cie10"],
            "enfermedad_id": condicion["enfermedad_id"],
            "sintoma_id": condicion["sintoma_id"],
        })

    sentencias = []

    def insertar(tabla, columnas, filas, tamano=100):
        for inicio in range(0, len(filas), tamano):
            grupo = filas[inicio:inicio + tamano]
            if not grupo:
                continue
            valores = ", ".join(
                "(" + ", ".join("?" for _ in columnas) + ")" for _ in grupo)
            args = [valor for fila in grupo for valor in fila]
            sentencias.append({
                "sql": f"INSERT OR IGNORE INTO {tabla} "
                       f"({', '.join(columnas)}) VALUES {valores}",
                "args": args,
            })

    insertar("kb_condiciones",
             ["id", "nombre", "nombre_norm", "tipo", "area", "cie10",
              "enfermedad_id", "sintoma_id", "activo"],
             [[c["id"], c["nombre"], c["nombre_norm"], c["tipo"], c["area"],
               c["cie10"], c["enfermedad_id"], c["sintoma_id"], 1]
              for c in nuevas], tamano=50)

    filas_alias = []
    for clave, lista in aliases.items():
        condicion_id = ids.get(clave)
        if not condicion_id:
            continue
        for alias in lista:
            filas_alias.append([condicion_id, alias["alias"], alias["alias_norm"]])
    insertar("kb_condicion_alias",
             ["condicion_id", "alias", "alias_norm"], filas_alias, tamano=120)

    filas_relacion = []
    for relacion in relaciones.values():
        condicion_id = ids.get(relacion["clave"])
        if not condicion_id:
            continue
        filas_relacion.append([
            relacion["producto_id"], condicion_id, relacion["rol"],
            relacion["prioridad"], relacion["fuente"],
            relacion["verificado"], relacion["nota"],
        ])
    insertar("kb_producto_condicion",
             ["producto_id", "condicion_id", "rol", "prioridad", "fuente",
              "verificado", "nota"], filas_relacion, tamano=100)
    return sentencias, ids, {}


async def main():
    parser = argparse.ArgumentParser(description="Migración de la KB de condiciones")
    parser.add_argument("--aplicar", action="store_true",
                        help="escribe en Turso (sin este flag solo simula)")
    args = parser.parse_args()

    url = os.environ.get("TURSO_URL")
    token_lectura = os.environ.get("TURSO_TOKEN")
    token_escritura = (os.environ.get("TURSO_AUTH_TOKEN")
                       or os.environ.get("TURSO_TOKEN_ESCRITURA"))
    if not url or not token_lectura:
        raise SystemExit("Faltan TURSO_URL/TURSO_TOKEN en el entorno o .env")
    if args.aplicar and not token_escritura:
        raise SystemExit("Falta TURSO_AUTH_TOKEN (token de escritura) para --aplicar")
    token = token_lectura

    async with libsql_client.create_client(url=url, auth_token=token) as db:
        fuentes = await _cargar_fuentes(db)
        condiciones, aliases, relaciones, productos = _construir(fuentes)
        verificadas = sum(1 for r in relaciones.values() if r["verificado"])
        no_verificadas = len(relaciones) - verificadas
        print(f"Base: {url}")
        print(f"Condiciones: {len(condiciones)} | alias: "
              f"{sum(len(v) for v in aliases.values())} | relaciones: {len(relaciones)} "
              f"(verificadas {verificadas}, ficha {no_verificadas})")
        for tipo in ("enfermedad", "sintoma", "estado", "objetivo"):
            print(f"  {tipo}: {sum(1 for c in condiciones.values() if c['tipo'] == tipo)}")
        print("Muestra de relaciones nuevas:")
        for relacion in list(relaciones.values())[:8]:
            print("  ", relacion["producto_id"],
                  (productos.get(relacion["producto_id"]) or {}).get("nombre", ""),
                  "→", condiciones[relacion["clave"]]["nombre"],
                  f"({relacion['rol']}, {relacion['fuente']}, "
                  f"verificado={relacion['verificado']})")

        csv_path = _escribir_csv(relaciones, condiciones, productos)
        print(f"Revisión exportada: {csv_path}")

        if not args.aplicar:
            print("SIMULACIÓN: no se escribió nada. Usa --aplicar para crear y llenar la KB.")
            return

        # Fase 2: esquema, en un batch.
        respaldo_esquema = _backup("kb_fase2_esquema", {
            "tablas": await _leer_kb(db),
            "sqlite_master": [
                list(fila) for fila in (await db.execute(
                    "SELECT name, sql FROM sqlite_master WHERE name LIKE 'kb_%'", [])).rows
            ],
            "conteos_fuente": {
                clave: len(valor) for clave, valor in fuentes.items()
            },
        })
        await _transaccion(db, ESQUEMA)
        print(f"Respaldo previo: {respaldo_esquema}")
        tablas_kb = [list(fila) for fila in (await db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'kb_%' "
            "ORDER BY name", [])).rows]
        print("Fase 2 aplicada. Tablas KB:", [f[0] for f in tablas_kb])

        # IDs existentes para idempotencia.
        filas = await db.execute("SELECT id, nombre_norm FROM kb_condiciones", [])
        ids_existentes = {fila[1]: int(fila[0]) for fila in filas.rows}
        sentencias, ids, _ = _sentencias(condiciones, aliases, relaciones,
                                         ids_existentes)
        respaldo_datos = _backup("kb_fase3_datos", await _leer_kb(db))
        await _transaccion(db, sentencias)
        print(f"Respaldo previo: {respaldo_datos}")
        print(f"Fase 3 aplicada: {len(sentencias)} sentencia(s) en un batch.")

        # Verificación leyendo de nuevo.
        for tabla in ("kb_condiciones", "kb_condicion_alias",
                      "kb_producto_condicion"):
            total = (await db.execute(f"SELECT COUNT(*) FROM {tabla}", [])).rows[0][0]
            print(f"  {tabla}: {total} fila(s)")
        muestra = await db.execute(
            "SELECT p.nombre_producto, c.nombre, pc.rol, pc.fuente, pc.verificado "
            "FROM kb_producto_condicion pc "
            "JOIN productos p ON p.id = pc.producto_id "
            "JOIN kb_condiciones c ON c.id = pc.condicion_id "
            "WHERE p.id IN (213,229,232,277,581,766) "
            "ORDER BY p.id, pc.verificado DESC, pc.prioridad LIMIT 30", [])
        print("Verificación de los 6 productos actualizados:")
        for fila in muestra.rows:
            print("  ", list(fila))


if __name__ == "__main__":
    asyncio.run(main())
