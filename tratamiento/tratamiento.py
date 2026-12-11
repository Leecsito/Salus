"""
tratamiento.py — Componente de tratamiento de SALUS.

Responsabilidad: a partir del historial clínico validado en sesión, buscar
enfermedades compatibles, sus protocolos y productos, aplicar el filtro de
seguridad y presentar una orientación con precauciones y aviso profesional.

Reglas:
- Solo se entra con `historial.intake_validado()` verdadero (además de la
  guarda central de flujo.py).
- Los datos clínicos se leen de `session['historial_clinico']` y NUNCA se
  escriben en Turso ni en los logs.
- Se consultan las tablas existentes con SELECT:
  `enf_enfermedades`, `enf_enfermedad_sintoma`, `enf_sintomas`,
  `tratamientos`, `tratamiento_productos`, `productos` y
  `enf_enfermedad_precaucion`.
- Solo se propone un producto si pasa el filtro de seguridad (siempre activo).
- Si hay señales de gravedad o no hay coincidencias/productos seguros, se
  recomienda acudir a un profesional y no se proponen productos.
- Transiciones: "venta" si el cliente acepta y hay productos, "producto" si
  pregunta por un producto concreto (handoff en el mismo turno).
"""
import asyncio
import hashlib
import html
import json
import logging
import re

from flask import session

from core.config import HISTORIAL_TURNOS
from core.seguridad_edad import detectar_edad, mensaje_sin_producto_edad
from core.seguridad_producto import filtrar_no_bloqueados
from historial import historial as comp_historial
from producto.contexto import ultimos_mensajes_texto
from producto.producto import responder as responder_producto
from tratamiento.database import (MAX_ENFERMEDADES, buscar_enfermedades,
                                  buscar_precauciones, buscar_tratamientos)
from tratamiento.seguridad import (evaluar_producto, hay_senales_gravedad,
                                   normalizar)
from venta.preparacion import preparar_venta

logger = logging.getLogger("salus.tratamiento")

# Filtro de disponibilidad: DESACTIVADO por defecto a pedido del negocio.
# Al ponerlo en True solo se muestran productos con oculto=0 y stock>0.
# El filtro de seguridad NO depende de esta constante: siempre está activo.
FILTRAR_DISPONIBILIDAD = False

# Estado propio de la fase en sesión (no contiene datos clínicos, solo un hash
# de la firma del historial y si el plan ya se presentó).
CLAVE_SESION = "tratamiento_actual"
VERSION_ESTADO = 1

AVISO_PROFESIONAL = (
    "⚠️ SALUS orienta y no reemplaza la valoración de un profesional de salud."
)

MENSAJE_SIN_DATOS = (
    "Antes de preparar tu tratamiento necesito completar tus datos clínicos. "
    "Sigamos con tu historial."
)

MENSAJE_ERROR = (
    "No pude consultar la información de tratamientos en este momento. "
    "Si tus síntomas son importantes, consulta a un profesional de salud.\n\n"
    + AVISO_PROFESIONAL
)

MENSAJE_VENTA = "Perfecto, te paso con el módulo de venta para continuar."

MENSAJE_SEGUIMIENTO = (
    "¿Quieres que te explique algún producto, revisemos tus datos o pasamos a la compra?"
)

MENSAJE_PRODUCTO_FALLIDO = (
    "No pude consultar ese producto en este momento. ¿Quieres intentar de nuevo?"
)

_RE_COMPRA = re.compile(
    r"\b(?:comprar|compra|pagar|pago|pedido|carrito|factura|"
    r"me lo llevo|me los llevo|me lo quedo|lo quiero|los quiero|"
    r"la quiero|las quiero|lo compro|los compro|quiero comprar|"
    r"quiero pagar|acepto|aceptar)\b"
)
_RE_COMPRA_NEGADA = re.compile(
    r"\bno\s+(?:quiero|deseo|voy\s+a)\s+(?:comprar|pagar)\b"
)
_RE_PRODUCTO = re.compile(
    r"\b(?:precio|cuanto cuesta|cuanto vale|costo|como se toma|"
    r"como tomar|como debo tomar|dosis|contraindicaciones|advertencias|"
    r"ingredientes|que contiene|que trae|ficha|para que sirve|"
    r"cuentame|muestrame|detalles|informacion|tienen|busco|producto)\b"
)
_RE_PRODUCTO_NEGADO = re.compile(
    r"\bno\s+(?:quiero|necesito|busco)\s+(?:un\s+|una\s+)?producto\b"
)
_RE_VER_PLAN = re.compile(
    r"\b(?:tratamiento|plan|protocolo|recomendacion|recomendaciones|"
    r"repiteme|ver de nuevo)\b"
)
_RE_DESPEDIDA = re.compile(
    r"^(?:no|nada|gracias|eso es todo|luego|adios|hasta luego|"
    r"no gracias|muchas gracias)$"
)
_RE_AFIRMACION = {"si", "claro", "dale", "de acuerdo", "ok", "acepto",
                  "me lo llevo", "lo quiero", "los quiero", "si quiero",
                  "continuar", "continuemos", "listo", "sigamos", "pasemos",
                  "vamos"}

_ORDINALES = (
    ("el primero", 0), ("la primera", 0), ("primero", 0), ("primera", 0),
    ("el segundo", 1), ("la segunda", 1), ("segundo", 1), ("segunda", 1),
    ("el tercero", 2), ("la tercera", 2), ("tercero", 2), ("tercera", 2),
)
_REFERENCIAS_SINGULARES = ("ese", "ese producto", "este", "este producto",
                           "el producto", "esa opcion", "esta opcion")
_PRESENTACIONES = ("gotas", "capsulas", "tabletas", "jarabe", "polvo",
                   "sobres", "crema", "aceite")


def _e(texto) -> str:
    """Escapa texto dinámico para el frontend (usa innerHTML)."""
    return html.escape(str(texto or ""), quote=False)


# ── Sesión y firma clínica ───────────────────────────────────────────────────

def _datos_clinicos() -> dict:
    estado = session.get(comp_historial.CLAVE_SESION) or {}
    datos = estado.get("datos") if isinstance(estado, dict) else {}
    return datos if isinstance(datos, dict) else {}


def _firma_historial(datos: dict) -> str:
    """Hash estable de los datos que cambian la recomendación (sin guardarlos)."""
    sintomas = []
    for sintoma in datos.get("sintomas") or []:
        if isinstance(sintoma, dict) and sintoma.get("id") is not None:
            sintomas.append(str(sintoma.get("id")))
    payload = {
        "sintomas": sorted(sintomas),
        "sintomas_texto": str(datos.get("sintomas_texto") or ""),
        "desde_cuando": str(datos.get("desde_cuando") or ""),
        "edad": datos.get("edad"),
        "embarazo_lactancia": str(datos.get("embarazo_lactancia") or ""),
        "enfermedades": str(datos.get("enfermedades") or ""),
        "medicamentos": str(datos.get("medicamentos") or ""),
        "alergias": str(datos.get("alergias") or ""),
    }
    crudo = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(crudo.encode("utf-8")).hexdigest()[:16]


def _leer_estado(firma: str) -> dict:
    estado = session.get(CLAVE_SESION)
    if (not isinstance(estado, dict)
            or estado.get("v") != VERSION_ESTADO
            or estado.get("firma") != firma):
        estado = {"v": VERSION_ESTADO, "firma": firma, "presentado": False}
    return estado


def _guardar_estado(estado: dict) -> None:
    session[CLAVE_SESION] = estado
    session.modified = True


# ── Datos y filtros ──────────────────────────────────────────────────────────

def _sintoma_ids(datos: dict) -> list[int]:
    ids = []
    vistos = set()
    for sintoma in datos.get("sintomas") or []:
        if not isinstance(sintoma, dict):
            continue
        try:
            numero = int(sintoma.get("id"))
        except (TypeError, ValueError):
            continue
        if numero not in vistos:
            ids.append(numero)
            vistos.add(numero)
    return ids


def _filtrar_disponibilidad(tratamientos: dict) -> dict:
    """Aplica oculto=0 y stock>0 solo si FILTRAR_DISPONIBILIDAD está activo."""
    if not FILTRAR_DISPONIBILIDAD:
        return tratamientos
    filtrados = {}
    for enfermedad_id, lista in tratamientos.items():
        nuevos = []
        for tratamiento in lista:
            productos = [
                p for p in tratamiento.get("productos", [])
                if p.get("disponible") and not p.get("oculto")
            ]
            if productos:
                nuevos.append({**tratamiento, "productos": productos})
        if nuevos:
            filtrados[enfermedad_id] = nuevos
    return filtrados


def _aplicar_seguridad(tratamientos: dict, datos: dict) -> tuple[dict, int]:
    """Descarta productos con conflictos y adjunta advertencias a los seguros."""
    filtrados = {}
    descartados = 0
    for enfermedad_id, lista in tratamientos.items():
        nuevos = []
        for tratamiento in lista:
            productos = []
            for producto in tratamiento.get("productos", []):
                evaluacion = evaluar_producto(producto, datos)
                if not evaluacion["permitido"]:
                    descartados += 1
                    continue
                productos.append({
                    **producto,
                    "avisos_seguridad": evaluacion["advertencias"],
                })
            if productos:
                nuevos.append({**tratamiento, "productos": productos})
        if nuevos:
            filtrados[enfermedad_id] = nuevos
    return filtrados, descartados


async def _construir(datos: dict, grave: bool) -> dict:
    """Consulta enfermedades, tratamientos y precauciones; aplica filtros."""
    enfermedades = await buscar_enfermedades(_sintoma_ids(datos), MAX_ENFERMEDADES)
    if not enfermedades:
        return {"enfermedades": [], "tratamientos": {}, "precauciones": {},
                "descartados": 0}

    ids = [e["id"] for e in enfermedades]
    if grave:
        # Con señales de gravedad no se consultan productos: solo precauciones.
        precauciones = await buscar_precauciones(ids)
        return {"enfermedades": enfermedades, "tratamientos": {},
                "precauciones": precauciones, "descartados": 0}

    tratamientos, precauciones = await asyncio.gather(
        buscar_tratamientos(ids), buscar_precauciones(ids))
    tratamientos = _filtrar_disponibilidad(tratamientos)
    tratamientos, descartados = _aplicar_seguridad(tratamientos, datos)
    return {
        "enfermedades": enfermedades,
        "tratamientos": tratamientos,
        "precauciones": precauciones,
        "descartados": descartados,
    }


def _productos_ofrecidos(resultado: dict) -> list[dict]:
    productos = []
    vistos = set()
    for enfermedad in resultado.get("enfermedades", []):
        for tratamiento in resultado.get("tratamientos", {}).get(enfermedad["id"], []):
            for producto in tratamiento.get("productos", []):
                pid = producto.get("id")
                if pid in vistos:
                    continue
                productos.append(producto)
                vistos.add(pid)
    return filtrar_no_bloqueados(productos)


# ── Presentación ─────────────────────────────────────────────────────────────

def _lineas_enfermedad(indice: int, enfermedad: dict, tratamientos: list,
                       precauciones: list, incluir_tratamientos: bool = True) -> list:
    titulo = f"{indice}. {_e(enfermedad.get('nombre'))}"
    codigo = enfermedad.get("codigo_cie10")
    if codigo:
        titulo += f" (CIE-10: {_e(codigo)})"
    lineas = [titulo]

    if precauciones:
        lineas.append("   Precauciones: " + " · ".join(_e(p) for p in precauciones))
    else:
        lineas.append("   Precauciones: no hay precauciones registradas.")

    if not incluir_tratamientos:
        return lineas

    if not tratamientos:
        lineas.append("   • No tengo un protocolo disponible para esta enfermedad.")
        return lineas

    for tratamiento in tratamientos:
        tipo = tratamiento.get("tipo") or "protocolo"
        duracion = tratamiento.get("duracion_dias")
        cabecera = f"   • {_e(tratamiento.get('nombre'))} ({_e(tipo)}"
        if duracion:
            cabecera += f", {duracion} días"
        cabecera += ")"
        lineas.append(cabecera)

        productos = tratamiento.get("productos") or []
        if not productos:
            lineas.append("     - Sin productos disponibles para este protocolo.")
            continue

        for producto in productos:
            linea = f"     - {_e(producto.get('nombre'))}"
            detalles = [producto.get("dosis"), producto.get("frecuencia")]
            if producto.get("duracion_dias"):
                detalles.append(f"{producto['duracion_dias']} días")
            detalles = [d for d in detalles if d]
            if detalles:
                linea += ": " + _e(" · ".join(detalles))

            extras = []
            if producto.get("precio"):
                extras.append(_e(producto["precio"]))
            if producto.get("enlace"):
                extras.append(_e(producto["enlace"]))
            if not producto.get("disponible"):
                extras.append("sin stock")
            if extras:
                linea += " · " + " · ".join(extras)
            lineas.append(linea)
            for aviso in producto.get("avisos_seguridad") or []:
                lineas.append(f"       ⚠️ {_e(aviso)}")
    return lineas


def _render_plan(resultado: dict) -> str:
    lineas = ["Según tus síntomas, estas son las orientaciones que encontré:", ""]
    for indice, enfermedad in enumerate(resultado["enfermedades"], 1):
        lineas.extend(_lineas_enfermedad(
            indice, enfermedad,
            resultado["tratamientos"].get(enfermedad["id"], []),
            resultado["precauciones"].get(enfermedad["id"], [])))
        lineas.append("")

    if resultado.get("descartados"):
        lineas.append(
            f"Por seguridad, omití {resultado['descartados']} producto(s) que no "
            "encajan con tu edad, embarazo/lactancia, enfermedades, medicamentos o alergias.")
        lineas.append("")
    lineas.append(AVISO_PROFESIONAL)
    return "\n".join(lineas).strip()


def _render_grave(enfermedades: list, precauciones: dict) -> str:
    lineas = [
        "⚠️ Por los síntomas que describes, necesitas una valoración médica urgente.",
        "No voy a recomendarte productos.",
        "",
    ]
    for indice, enfermedad in enumerate(enfermedades, 1):
        lineas.extend(_lineas_enfermedad(
            indice, enfermedad, [], precauciones.get(enfermedad["id"], []),
            incluir_tratamientos=False))
        lineas.append("")
    lineas.append(AVISO_PROFESIONAL)
    return "\n".join(lineas).strip()


def _render_sin_coincidencias() -> str:
    return (
        "No encontré una enfermedad compatible con los síntomas registrados.\n\n"
        "Para una orientación segura, acude a un profesional de salud.\n\n"
        + AVISO_PROFESIONAL
    )


def _render_sin_productos(enfermedades: list, precauciones: dict) -> str:
    lineas = [
        "Encontré enfermedades compatibles, pero no tengo productos disponibles para tu caso.",
        "Acude a un profesional de salud para una valoración personalizada.",
        "",
    ]
    for indice, enfermedad in enumerate(enfermedades, 1):
        lineas.extend(_lineas_enfermedad(
            indice, enfermedad, [], precauciones.get(enfermedad["id"], []),
            incluir_tratamientos=False))
        lineas.append("")
    lineas.append(AVISO_PROFESIONAL)
    return "\n".join(lineas).strip()


# ── Intenciones y transiciones ──────────────────────────────────────────────

def _es_afirmacion(mensaje: str) -> bool:
    plano = normalizar(mensaje)
    plano = re.sub(r"\b(?:por favor|gracias)\b", "", plano).strip()
    return plano in _RE_AFIRMACION


def _pide_compra(mensaje: str, presentado: bool) -> bool:
    plano = normalizar(mensaje)
    if _RE_COMPRA_NEGADA.search(plano):
        return False
    if _RE_COMPRA.search(plano):
        return True
    return presentado and _es_afirmacion(mensaje)


def _pide_producto(mensaje: str) -> bool:
    plano = normalizar(mensaje)
    if _RE_PRODUCTO_NEGADO.search(plano):
        return False
    if _RE_PRODUCTO.search(plano):
        return True
    if any(patron in plano for patron, _ in _ORDINALES):
        return True
    if any(referencia in plano for referencia in _REFERENCIAS_SINGULARES):
        return True
    return any(presentacion in plano for presentacion in _PRESENTACIONES)


def _pide_ver_plan(mensaje: str) -> bool:
    plano = normalizar(mensaje)
    if re.search(r"\bno\s+(?:quiero|necesito)\s+(?:el\s+|un\s+)?"
                 r"(?:tratamiento|plan|protocolo)\b", plano):
        return False
    return bool(_RE_VER_PLAN.search(plano))


def _es_despedida(mensaje: str) -> bool:
    return bool(_RE_DESPEDIDA.match(normalizar(mensaje)))


def _mensaje_producto(mensaje: str, producto: dict) -> str:
    """
    Reescribe la consulta con el producto explícito y sin el contexto clínico.
    Así el handoff no arrastra datos de salud a los logs de la fase producto.
    """
    nombre = producto.get("nombre", "")
    plano = normalizar(mensaje)
    if any(p in plano for p in ("precio", "cuanto cuesta", "cuanto vale", "costo")):
        return f"¿Cuánto cuesta {nombre}?"
    if any(p in plano for p in ("como se toma", "como tomar", "dosis")):
        return f"¿Cómo se toma {nombre}?"
    if any(p in plano for p in ("contraindicaciones", "advertencias")):
        return f"¿Qué contraindicaciones y advertencias tiene {nombre}?"
    if "para que sirve" in plano or "sirve para" in plano:
        return f"¿Para qué sirve {nombre}?"
    return f"Cuéntame de {nombre}"


def _resolver_mensaje_producto(mensaje: str, productos: list[dict]) -> str:
    """Añade el nombre del producto cuando el cliente usa ordinales o 'ese'."""
    plano = normalizar(mensaje)
    if not productos:
        return mensaje

    for producto in productos:
        nombre_n = normalizar(producto.get("nombre", ""))
        if nombre_n and nombre_n in plano:
            return _mensaje_producto(mensaje, producto)

    for patron, indice in _ORDINALES:
        if patron in plano and indice < len(productos):
            return _mensaje_producto(mensaje, productos[indice])

    if len(productos) == 1 and any(r in plano for r in _REFERENCIAS_SINGULARES):
        return _mensaje_producto(mensaje, productos[0])

    for presentacion in _PRESENTACIONES:
        if presentacion not in plano:
            continue
        coincidencias = [
            p for p in productos
            if presentacion in normalizar(p.get("nombre", ""))
        ]
        if len(coincidencias) == 1:
            return _mensaje_producto(mensaje, coincidencias[0])
    return mensaje


def _handoff_producto(mensaje: str, historial: list):
    """Pasa a producto y devuelve SOLO su respuesta, en el mismo turno."""
    historial_limpio = ultimos_mensajes_texto(historial, HISTORIAL_TURNOS)
    try:
        respuesta, siguiente_fase, historial_producto = responder_producto(
            mensaje, historial_limpio)
        if siguiente_fase not in ("producto", "venta", "historial"):
            siguiente_fase = "producto"
        logger.info("Tratamiento | handoff a producto | fase=%s", siguiente_fase)
        return respuesta, siguiente_fase, historial_producto
    except Exception as e:
        logger.error("Tratamiento | falló el handoff a producto: %s", e, exc_info=True)
        return MENSAJE_PRODUCTO_FALLIDO, "producto", historial_limpio


# ── Entrada pública ─────────────────────────────────────────────────────────

def responder(mensaje_usuario: str, historial: list):
    """
    Firma estándar de componente: (mensaje, historial) -> (respuesta, siguiente_fase, historial).

    - Solo actúa si el intake clínico está validado; si no, vuelve a historial.
    - El plan se presenta en el primer turno (o al pedirlo de nuevo).
    - "venta" si el cliente acepta y hay productos seguros; "producto" si
      pregunta por un producto concreto (handoff en el mismo turno).
    - Devuelve `historial=[]` para no duplicar datos de salud en la cookie.
    """
    if not comp_historial.intake_validado():
        logger.warning("Tratamiento | intake clínico no validado → historial")
        return MENSAJE_SIN_DATOS, "historial", []

    mensaje = (mensaje_usuario or "").strip()
    edad_mensaje = detectar_edad(mensaje)
    datos = _datos_clinicos()
    if edad_mensaje is not None:
        datos = dict(datos)
        datos["edad"] = edad_mensaje

    firma = _firma_historial(datos)
    estado = _leer_estado(firma)
    presentado = bool(estado.get("presentado"))

    grave = bool(hay_senales_gravedad(datos))
    try:
        resultado = asyncio.run(_construir(datos, grave))
    except Exception as e:
        logger.error("Tratamiento | falló la consulta de datos: %s", e, exc_info=True)
        return MENSAJE_ERROR, "tratamiento", []

    productos = _productos_ofrecidos(resultado)
    if edad_mensaje is not None and resultado.get("enfermedades") and not productos:
        logger.info("Tratamiento | sin productos seguros para edad=%s", edad_mensaje)
        return mensaje_sin_producto_edad(edad_mensaje), "tratamiento", []

    if grave:
        logger.info("Tratamiento | señales de gravedad → solo orientación médica")
        return _render_grave(resultado["enfermedades"], resultado["precauciones"]), \
            "tratamiento", []

    quiere_compra = _pide_compra(mensaje, presentado)
    # No se vende antes de mostrar el plan: primero el cliente debe ver las
    # opciones. Después de presentado, "sí"/"lo quiero"/"comprar" pasa a venta.
    if presentado and quiere_compra and productos:
        items = [{"producto_id": p.get("id"), "cantidad": 1}
                 for p in productos if p.get("id") is not None]
        preparar_venta(items, modo="nuevo")
        logger.info("Tratamiento | aceptación del plan → venta | productos=%d",
                    len(productos))
        return MENSAJE_VENTA, "venta", []

    if not quiere_compra and _pide_producto(mensaje):
        mensaje_producto = _resolver_mensaje_producto(mensaje, productos)
        return _handoff_producto(mensaje_producto, historial)

    if not resultado["enfermedades"]:
        logger.info("Tratamiento | sin enfermedades compatibles")
        return _render_sin_coincidencias(), "tratamiento", []

    if not productos:
        logger.info("Tratamiento | enfermedades=%d | sin productos seguros",
                    len(resultado["enfermedades"]))
        return _render_sin_productos(resultado["enfermedades"],
                                     resultado["precauciones"]), "tratamiento", []

    if not presentado or _pide_ver_plan(mensaje):
        respuesta = _render_plan(resultado)
        estado["presentado"] = True
        _guardar_estado(estado)
        logger.info("Tratamiento | plan presentado | enfermedades=%d | productos=%d | descartados=%d",
                    len(resultado["enfermedades"]), len(productos),
                    resultado.get("descartados", 0))
        return respuesta, "tratamiento", []

    if _es_despedida(mensaje):
        return "De acuerdo. Si más adelante quieres revisar otra opción, aquí estoy.", \
            "tratamiento", []

    return MENSAJE_SEGUIMIENTO, "tratamiento", []
