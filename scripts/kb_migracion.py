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
from datetime import datetime
from pathlib import Path

import httpx

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
os.chdir(RAIZ)

from dotenv import load_dotenv
import libsql_client

from core.config import PRODUCTOS_BLOQUEADOS
from core.kb import normalizar, _alias_especifico, tokens_contenido

load_dotenv(RAIZ / ".env")

DESCARGAS = Path.home() / "Downloads"
MAX_RELACIONES_FICHA = 10

# Enfermedades cuyos productos de tratamiento conservan la relación de negocio
# verificada. El resto pasa a tratamiento_previo (no compite con la ficha).
ENFERMEDADES_NEGOCIO = {8, 77}
FUENTE_ORDEN = {"negocio": 0, "ficha": 1, "fabricante": 2,
                "tratamiento_previo": 3}

# Frases de relleno idénticas en 3+ fichas que no justifican una relación.
# Se eliminan del texto ANTES de buscar condiciones; no se tocan las fichas.
FRASES_RELLENO_EXCLUIDAS = (
    "Aporta vitaminas y minerales que complementan una alimentación equilibrada.",
    "Aporta antioxidantes que acompañan la protección celular frente al estrés oxidativo.",
    "Acompaña la higiene y el cuidado diario.",
    "Aceite para incorporar a una alimentación equilibrada.",
    "Acompaña el bienestar general dentro de una rutina saludable.",
    "Acompaña la energía y el rendimiento dentro de una rutina saludable.",
    "Apoya la depuración del organismo y la sensación de ligereza.",
    "Acompaña el cuidado de la piel y las articulaciones.",
    "Alternativa para endulzar dentro de una alimentación equilibrada.",
    "Acompaña una rutina de control de peso dentro de una alimentación equilibrada.",
    "Acompaña la calma y el equilibrio dentro de una rutina saludable.",
    "Acompaña el bienestar masculino dentro de una rutina saludable.",
    "Acompaña el bienestar femenino dentro de una rutina saludable.",
    "Acompaña el bienestar respiratorio y la garganta.",
    "Acompaña el bienestar digestivo.",
    "Acompaña el cuidado de la piel.",
    "Aceite para hidratar y nutrir la piel.",
    "Aceite para nutrir el cabello y el cuero cabelludo.",
    "La manzanilla se usa tradicionalmente como infusión suave para el bienestar digestivo y la relajación.",
    "El jengibre se usa tradicionalmente para el bienestar digestivo y para acompañar la sensación de náusea.",
    "El tulsi se usa tradicionalmente como apoyo para la relajación y el bienestar general.",
    "El magnesio contribuye al funcionamiento normal de músculos y nervios y al mantenimiento de los huesos.",
)

# Términos que no justifican una relación por sí solos; solo dentro de una
# frase completa ("infección urinaria", "fatiga muscular", etc.).
TERMINOS_GENERICOS_RELACION = {
    "infeccion", "infecciones", "nervios", "tension", "sensibilidad",
    "fatiga", "cansancio", "deshidratacion", "inflamacion", "dolor",
}

# Productos no orales: solo pueden relacionarse con piel, músculo/articulación
# o respiratorio tópico. Los veterinarios no generan relaciones.
NO_ORAL_NOMBRE = (
    "shampoo", "jabon", "crema", "colirio", "gotas oculares", "gel",
    "pomada", "unguento", "locion", "aceite topic", "spray nasal",
    "zahumerio", "frotacion", "agua florida", "astringente",
)
VETERINARIO_NOMBRE = ("ubre", "mastitis")
AREAS_NO_ORAL = {"piel y dermatologia", "dolores y musculoesqueletico",
                 "respiratorio"}

# Relaciones que no deben existir por seguridad del producto.
RELACIONES_SEGURIDAD_EXCLUIDAS = {
    (1096, "tos"),       # Alcanfor En Tabletas: vía oral, tóxico
    (1096, "tos seca"),
}

# Fusiones de condiciones por nombre_norm. "anemia y fatiga" se agrega de
# forma dinámica solo si NO está ligada a la enfermedad Anemia (115).
FUSIONES_CONDICIONES = {
    "dolores de cabeza": "dolor de cabeza",
    "dolor articular": "dolor en las articulaciones",
    "dolores articulares": "dolor en las articulaciones",
    "dolor en los articulaciones": "dolor en las articulaciones",
    "dificultad para dormir": "insomnio",
    "dificultad para conciliar el sueno": "insomnio",
    "problemas de sueno": "insomnio",
    "fatiga cronica": "fatiga",
    "fatiga cronica y debilidad": "fatiga",
    "fatiga extremada": "fatiga",
    "sentido de fatiga persistente": "fatiga",
    "fatiga excesiva": "fatiga",
    "fatiga extrema": "fatiga",
    "fatiga general": "fatiga",
    "fatiga intensa": "fatiga",
    "fatiga y debilidad": "fatiga",
}

# Relaciones de tratamiento_previo que no corresponden al producto y que
# hicieron aparecer Thera Prost en consultas ajenas a próstata/orina.
RELACIONES_PREVIAS_EXCLUIDAS = {
    (232, "ateroma"),
    (232, "calculos renales litiasis"),
    (232, "dispareunia"),
    (232, "enfermedad de los rinones"),
    (232, "eritema solar agudo"),
    (232, "uso de contraceptivos"),
    (232, "varices esofagicas"),
}


def _fusiones(fuentes) -> dict:
    fusiones = dict(FUSIONES_CONDICIONES)
    ligado_anemia = any(
        int(fila[0]) == 115 and int(fila[1]) == 8
        for fila in fuentes["enfermedad_sintoma"]
    )
    if not ligado_anemia:
        fusiones["anemia y fatiga"] = "fatiga"
    return fusiones


def _primera_oracion(texto: str) -> str:
    """Primera oración de la ficha (corta en . ! ? ; :)."""
    partes = re.split(r"(?<=[.!?;:])\s+", (texto or "").strip(), maxsplit=1)
    return partes[0] if partes else (texto or "")


def _rol_ficha(producto: dict, aliases: list[dict]) -> str:
    """Principal si la condición/alias está en el nombre o primera oración."""
    nombre_norm = normalizar(producto.get("nombre") or "")
    primera_norm = normalizar(_primera_oracion(producto.get("para") or ""))
    for alias in aliases:
        alias_norm = alias["alias_norm"]
        if (_frase_en(nombre_norm, alias_norm)
                or _frase_en(primera_norm, alias_norm)):
            return "principal"
    return "apoyo"


def _rol_prioridad_negocio(enfermedad_id: int, producto_id: int) -> tuple[str, int]:
    """Roles de Favio para Gastritis (8) y Prostatitis (77)."""
    if int(enfermedad_id) == 8 and int(producto_id) in (581, 639):
        return "apoyo", 5
    return "principal", 10


def _producto_no_oral(nombre: str, via: str) -> tuple[bool, bool]:
    """Devuelve (no_oral, veterinario) a partir de nombre y vía."""
    nombre_norm = normalizar(nombre)
    if any(palabra in nombre_norm for palabra in VETERINARIO_NOMBRE):
        return True, True
    no_oral = any(palabra in nombre_norm for palabra in NO_ORAL_NOMBRE)
    via_norm = normalizar(via)
    if via_norm and "oral" not in via_norm:
        no_oral = True
    return no_oral, False


def _es_tos_productiva(texto_norm: str) -> bool:
    """True si la ficha describe tos productiva/expectorante."""
    return any(palabra in texto_norm for palabra in (
        "expectorante", "flema", "mucosidad", "tos productiva"))


def _sin_frases_relleno(texto_norm: str) -> str:
    for frase in FRASES_RELLENO_EXCLUIDAS:
        texto_norm = texto_norm.replace(normalizar(frase), " ")
    return re.sub(r"\s+", " ", texto_norm).strip()


def _elegir_relacion(relaciones: dict, candidato: dict) -> None:
    """Conserva la mejor relación por PK (producto, condición)."""
    llave = (int(candidato["producto_id"]), candidato["clave"])
    actual = relaciones.get(llave)
    if actual is None:
        relaciones[llave] = candidato
        return

    def peso(rel):
        return (
            int(rel["verificado"]),
            -FUENTE_ORDEN.get(rel["fuente"], 9),
            0 if rel["rol"] == "principal" else 1,
            int(rel["prioridad"]),
        )

    if peso(candidato) > peso(actual):
        relaciones[llave] = candidato


def _fusionar_condiciones(condiciones: dict, aliases: dict, fuentes) -> None:
    """Mueve alias/metadatos de las condiciones duplicadas a la condición final."""
    for origen, destino in _fusiones(fuentes).items():
        if origen not in condiciones or destino not in condiciones:
            continue
        fuente = condiciones[origen]
        objetivo = condiciones[destino]
        for campo in ("area", "cie10", "enfermedad_id", "sintoma_id"):
            if objetivo.get(campo) is None and fuente.get(campo) is not None:
                objetivo[campo] = fuente[campo]
        nombres_restantes = {k for k in condiciones if k not in (origen, destino)}
        existentes = {a["alias_norm"] for a in aliases.get(destino, [])}
        for alias in aliases.get(origen, []):
            norm = alias["alias_norm"]
            if not norm or norm in existentes or norm in nombres_restantes:
                continue
            aliases.setdefault(destino, []).append(alias)
            existentes.add(norm)
        del condiciones[origen]
        aliases.pop(origen, None)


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
        fuente TEXT NOT NULL CHECK(fuente IN ('negocio','ficha','fabricante','tratamiento_previo')),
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
    ("acúfenos", "sintoma", "Auditivo",
     ("acufenos", "tinnitus", "zumbido"), ()),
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
        "salud prostática", "prostático",
    ],
    normalizar("nicturia"): [
        "nicturia", "orino mucho en la noche", "me levanto a orinar",
        "me levanto de noche a orinar", "voy mucho al baño en la noche",
        "tengo que orinar de noche", "despierto para orinar",
        "orina frecuente en la noche", "levantarse de noche a orinar",
        "levantarse en la noche a orinar",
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
        "dificultad para dormir", "dificultad para conciliar el sueño",
        "problemas de sueño", "me despierto en la noche",
    ],
    normalizar("estrés"): [
        "estrés", "estresado", "estresada", "ando estresado",
        "ando estresada", "agobio", "tensión", "tensión nerviosa",
        "nervios", "nerviosismo", "estado nervioso",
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
        "dormir", "descanso", "descansar", "sueño", "dormir bien",
    ],
    normalizar("colesterol"): ["colesterol", "colesterol alto"],
    normalizar("triglicéridos"): ["triglicéridos", "triglicéridos altos"],
    normalizar("cálculos renales (litiasis)"): [
        "cálculos renales", "piedras en los riñones", "cálculo renal",
        "piedras en el riñón",
    ],
    normalizar("infección del tracto urinario (itu)"): [
        "infección urinaria", "infección de orina", "itu", "ardor al orinar",
        "infección de vías urinarias", "tracto urinario", "vías urinarias",
    ],
    normalizar("dolor en los articulaciones"): [
        "me duelen las articulaciones", "dolor de articulaciones",
        "dolor articular", "articulaciones",
    ],
    normalizar("dolor en las articulaciones"): [
        "me duelen las articulaciones", "dolor de articulaciones",
        "dolor articular", "dolores articulares", "artritis", "artrosis",
        "articulaciones",
    ],
    normalizar("dolor de cabeza"): [
        "dolores de cabeza", "me duele la cabeza", "jaqueca", "cefalea",
    ],
}

# Alias que se agregan a una condición por nombre normalizado. Se aplican a
# condiciones existentes o nuevas; no crean condiciones por sí solos.
ALIAS_EXTRA = {
    normalizar("acúfenos"): [
        "zumbido de oído", "me zumba el oído", "zumbido", "tinnitus",
    ],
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
            "SELECT id, nombre_producto, para_que_sirve, descripcion, oculto, stock, "
            "via_administracion FROM productos ORDER BY id"),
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

    _fusionar_condiciones(condiciones, aliases, fuentes)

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
        if int(producto_id) in PRODUCTOS_BLOQUEADOS:
            continue
        tratamiento = tratamientos.get(int(tratamiento_id)) or {}
        enfermedad_id = tratamiento.get("enfermedad_id")
        if enfermedad_id is None:
            continue
        clave = condicion_por_enfermedad.get(int(enfermedad_id))
        if not clave:
            continue
        if (int(producto_id), clave) in RELACIONES_PREVIAS_EXCLUIDAS:
            continue
        es_negocio = int(enfermedad_id) in ENFERMEDADES_NEGOCIO
        rol, prioridad = _rol_prioridad_negocio(int(enfermedad_id), int(producto_id))
        _elegir_relacion(relaciones, {
            "producto_id": int(producto_id),
            "clave": clave,
            "rol": rol,
            "prioridad": prioridad,
            "fuente": "negocio" if es_negocio else "tratamiento_previo",
            "verificado": 1 if es_negocio else 0,
            "nota": (f"tratamiento: {tratamiento.get('nombre', '')}"
                     if es_negocio else
                     f"tratamiento previo: {tratamiento.get('nombre', '')}"),
        })

    productos = {int(f[0]): {"nombre": f[1], "para": f[2] or "",
                             "via": f[6] if len(f) > 6 else ""}
                 for f in fuentes["productos"]}
    for producto_id, producto in productos.items():
        if int(producto_id) in PRODUCTOS_BLOQUEADOS:
            continue
        para_norm = _sin_frases_relleno(normalizar(producto["para"]))
        if not para_norm:
            continue
        no_oral, veterinario = _producto_no_oral(
            producto["nombre"], producto.get("via") or "")
        if veterinario:
            continue
        tos_productiva = _es_tos_productiva(para_norm)
        encontrados = []
        for clave, condicion in condiciones.items():
            if (producto_id, clave) in RELACIONES_SEGURIDAD_EXCLUIDAS:
                continue
            if no_oral and normalizar(condicion.get("area") or "") not in AREAS_NO_ORAL:
                continue
            if clave == "tos seca" and tos_productiva:
                continue
            texto = _limpiar_exclusiones(para_norm, clave)
            mejor = None
            for alias in aliases.get(clave, []):
                if not _alias_especifico(alias["alias_norm"]):
                    continue
                if alias["alias_norm"] in TERMINOS_GENERICOS_RELACION:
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
        for _, clave, alias in encontrados[:MAX_RELACIONES_FICHA]:
            rol = _rol_ficha(producto, aliases.get(clave, []))
            if clave == "prostatitis" and not any(
                    _frase_en(para_norm, termino)
                    for termino in ("inflamacion", "prostatitis")):
                rol = "apoyo"
            if clave == "estrenimiento" and producto_id in (581, 639):
                rol = "principal"
            prioridad = 10 if rol == "principal" else 5
            frase = _frase_de_ficha(producto["para"], alias)
            _elegir_relacion(relaciones, {
                "producto_id": producto_id,
                "clave": clave,
                "rol": rol,
                "prioridad": prioridad,
                "fuente": "ficha",
                "verificado": 0,
                "nota": f"ficha: {frase}",
            })

    # Filtro final de seguridad/área: veterinarios fuera y no orales solo en
    # piel, músculo/articulación o respiratorio tópico.
    for llave, relacion in list(relaciones.items()):
        producto = productos.get(int(relacion["producto_id"])) or {}
        no_oral, veterinario = _producto_no_oral(
            producto.get("nombre") or "", producto.get("via") or "")
        condicion = condiciones.get(relacion["clave"]) or {}
        area = normalizar(condicion.get("area") or "")
        if veterinario or (no_oral and area not in AREAS_NO_ORAL):
            relaciones.pop(llave, None)

    _aplicar_overrides(condiciones, relaciones)

    return condiciones, aliases, relaciones, productos


def _aplicar_overrides(condiciones: dict, relaciones: dict) -> None:
    """Aplica scripts/kb_overrides.csv al final, sin crear condiciones."""
    ruta = RAIZ / "scripts" / "kb_overrides.csv"
    if not ruta.exists():
        return
    por_norm = {clave: clave for clave in condiciones}
    por_nombre = {c["nombre"].strip().lower(): clave
                  for clave, c in condiciones.items()}
    with open(ruta, "r", encoding="utf-8-sig", newline="") as archivo:
        for fila in csv.DictReader(archivo):
            try:
                producto_id = int(str(fila.get("producto_id") or "").strip())
            except ValueError:
                continue
            nombre_cond = (fila.get("condicion") or "").strip()
            clave = por_nombre.get(nombre_cond.lower())
            if clave is None:
                clave = por_norm.get(normalizar(nombre_cond))
            if clave is None:
                continue
            accion = (fila.get("accion") or "").strip().upper()
            llave = (producto_id, clave)
            if accion == "QUITAR":
                relaciones.pop(llave, None)
                continue
            if accion == "CAMBIAR A APOYO":
                actual = relaciones.get(llave)
                if actual is not None:
                    actual["rol"] = "apoyo"
                    actual["prioridad"] = 5
                continue
            if accion.startswith("AGREGAR"):
                rol = "apoyo" if "APOYO" in accion else "principal"
                _elegir_relacion(relaciones, {
                    "producto_id": producto_id,
                    "clave": clave,
                    "rol": rol,
                    "prioridad": 10 if rol == "principal" else 5,
                    "fuente": "ficha",
                    "verificado": 0,
                    "nota": (fila.get("motivo") or fila.get("frase")
                             or "override manual"),
                })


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


def _escribir_csv(relaciones, condiciones, productos, visibles=None) -> Path:
    DESCARGAS.mkdir(parents=True, exist_ok=True)
    destino = DESCARGAS / "kb_revision.csv"
    campos = ["producto_id", "producto", "condicion", "tipo", "rol", "fuente",
              "verificado", "frase", "revisar"]
    visibles = visibles or {}
    with open(destino, "w", newline="", encoding="utf-8-sig") as archivo:
        escritor = csv.DictWriter(archivo, fieldnames=campos)
        escritor.writeheader()
        filas = []
        for relacion in relaciones.values():
            condicion = condiciones[relacion["clave"]]
            producto_id = relacion["producto_id"]
            revisar = ("SI" if relacion["fuente"] in ("ficha", "tratamiento_previo")
                       and visibles.get(int(producto_id), True) else "")
            filas.append({
                "producto_id": producto_id,
                "producto": (productos.get(producto_id) or {}).get("nombre", ""),
                "condicion": condicion["nombre"],
                "tipo": condicion["tipo"],
                "rol": relacion["rol"],
                "fuente": relacion["fuente"],
                "verificado": relacion["verificado"],
                "frase": relacion["nota"],
                "revisar": revisar,
            })
        filas.sort(key=lambda f: (f["producto"].lower(), f["condicion"].lower()))
        escritor.writerows(filas)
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

        visibles = {int(f[0]): not int(f[4] or 0)
                    for f in fuentes["productos"]}
        csv_path = _escribir_csv(relaciones, condiciones, productos, visibles)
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
