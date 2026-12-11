"""
venta.py — Componente de venta de SALUS.

Flujo:
1. Entrada desde `tratamiento` (productos seguros del plan aceptado) o desde
   `producto` (producto elegido). Las fases previas dejan una semilla en
   `session['venta_seed']`; aquí se cargan precios/promos actuales.
2. Resumen del pedido con cantidades, precio unitario, subtotal y total.
   El cliente puede cambiar cantidades o quitar productos.
3. Se piden nombre y teléfono (uno por uno).
4. Al confirmar se registra cliente anónimo + factura + ítems en UNA
   transacción de Turso y se devuelve el enlace de WhatsApp con ID y PIN.
5. Al terminar pasa a `atencion`; si el cliente quiere agregar algo más,
   pasa a `producto` y conserva el carrito.

Privacidad:
- No se guardan datos de salud en la factura, los ítems ni las notas.
- La factura solo lleva IDs de producto, cantidades y precios.
- No se registran en logs nombres, teléfonos, productos ni valores clínicos.
"""
import asyncio
import html
import logging
import re
import secrets
import time
import unicodedata

from flask import session

from core.config import HISTORIAL_TURNOS
from core.seguridad_producto import menciona_producto_bloqueado
from producto.contexto import ultimos_mensajes_texto
from producto.producto import responder as responder_producto
from tratamiento import tratamiento as comp_tratamiento
from venta.database import cargar_productos, confirmar_pedido
from venta.preparacion import (consumir_seed, limpiar_semilla, marcar_agregando,
                               preparar_venta)
from venta.precios import calcular_item
from venta.whatsapp import construir_mensaje, construir_url

logger = logging.getLogger("salus.venta")

# Estado de la venta en sesión. No contiene datos clínicos.
CLAVE_SESION = "venta_actual"
VERSION_ESTADO = 1
ETAPAS = ("resumen", "nombre", "telefono", "confirmar")

MENSAJE_SIN_PEDIDO = (
    "No tengo un pedido en curso. Dime qué producto quieres comprar."
)
MENSAJE_CANCELADO = "Pedido cancelado. ¿En qué más puedo ayudarte?"
MENSAJE_PRODUCTO_FALLIDO = (
    "No pude consultar ese producto en este momento. ¿Quieres intentar de nuevo?"
)
MENSAJE_ERROR_TURSO = (
    "No pude registrar tu pedido en este momento. No se generó ninguna clave "
    "ni cobro. Revisa tu conexión y dime «reintentar» para volver a intentarlo."
)
MENSAJE_CARRITO_VACIO = (
    "Tu pedido quedó vacío. Dime qué producto quieres agregar."
)
INSTRUCCIONES_CARRITO = (
    "Puedes ajustar tu pedido así: «pon 2 en el 1», «quita el 2», "
    "«agrega 1 de [producto]» o «quita [producto]». "
    "Cuando esté listo, dime «continuar»."
)

_PALABRAS_NO_NOMBRE = {
    "continuar", "listo", "siguiente", "confirmar", "confirmo", "cancelar",
    "si", "no", "ok", "dale", "reintentar", "ninguno", "ninguna",
}

_RE_QUITAR = re.compile(
    r"\b(?:quita|quitar|elimina|eliminar|saca|sacar|borra|borrar)\b")
_RE_AGREGAR = re.compile(
    r"\b(?:agrega|agregar|añade|anade|suma|sumar|sube|subir|aumenta|aumentar)\b")
_RE_BAJAR = re.compile(r"\b(?:baja|bajar|resta|restar|menos\s+\d{1,3})\b")
_RE_PONER = re.compile(r"\b(?:pon|poner|deja|dejar|cambia|cambiar)\b")
_RE_AGREGAR_TAMBIEN = re.compile(
    r"\b(?:agrega|agregar|anade|anadir|suma|sumar)\b.*\btambien\b"
    r"|\bquiero\s+tambien\b")
_RE_CANTIDAD = re.compile(
    r"\b(?:pon|poner|deja|dejar|cambia|cambiar|agrega|agregar|añade|anade|"
    r"suma|sumar|sube|subir|aumenta|aumentar|baja|bajar|resta|restar|menos|"
    r"quita|quitar|elimina|eliminar|saca|sacar|borra|borrar)\s+(\d{1,3})\b")
_RE_INDICE = re.compile(
    r"\b(?:el|la|los|las|al|del|item|producto)\s+(\d{1,2})\b")
_RE_ORDINALES = (
    ("el primero", 0), ("la primera", 0), ("primero", 0), ("primera", 0),
    ("el segundo", 1), ("la segunda", 1), ("segundo", 1), ("segunda", 1),
    ("el tercero", 2), ("la tercera", 2), ("tercero", 2), ("tercera", 2),
)
_TOKENS_IGNORADOS = {
    "de", "del", "la", "las", "el", "los", "un", "una", "unos", "unas",
    "y", "o", "con", "sin", "para", "por", "al", "en", "ml", "mg", "g",
    "capsulas", "capsula", "tabletas", "tableta", "gotas", "gotero",
    "jarabe", "polvo", "sobres", "sobre", "crema", "aceite", "softgels",
    "producto", "productos",
}


def _e(texto) -> str:
    return html.escape(str(texto or ""), quote=False)


def _normalizar(texto: str) -> str:
    plano = "".join(
        c for c in unicodedata.normalize("NFKD", str(texto or ""))
        if not unicodedata.combining(c)
    ).lower()
    plano = re.sub(r"[^a-z0-9]+", " ", plano)
    return re.sub(r"\s+", " ", plano).strip()


def _generar_pin() -> str:
    """PIN de 4 dígitos, mismo rango que la tienda (1000-9999)."""
    return str(1000 + secrets.randbelow(9000))


def _afiliado_id() -> int | None:
    """Lee el afiliado de la sesión (directo o con el formato ng_afiliado)."""
    directo = session.get("afiliado_id")
    try:
        numero = int(directo)
        if numero > 0:
            return numero
    except (TypeError, ValueError):
        pass

    datos = session.get("ng_afiliado")
    if isinstance(datos, dict):
        try:
            expira = float(datos.get("expira") or 0)
        except (TypeError, ValueError):
            expira = 0
        if not expira or expira < time.time() * 1000:
            return None
        try:
            numero = int(datos.get("codigo"))
            return numero if numero > 0 else None
        except (TypeError, ValueError):
            return None
    return None


# ── Estado de sesión ─────────────────────────────────────────────────────────

def _leer_estado() -> dict | None:
    estado = session.get(CLAVE_SESION)
    if not isinstance(estado, dict) or estado.get("v") != VERSION_ESTADO:
        return None
    if not isinstance(estado.get("items"), list):
        return None
    if estado.get("etapa") not in ETAPAS:
        estado["etapa"] = "resumen"
    if not isinstance(estado.get("nombre"), str):
        estado["nombre"] = ""
    if not isinstance(estado.get("telefono"), str):
        estado["telefono"] = ""
    return estado


def _guardar_estado(estado: dict) -> None:
    session[CLAVE_SESION] = estado
    session.modified = True


def _limpiar_estado() -> None:
    session.pop(CLAVE_SESION, None)
    limpiar_semilla()
    session.modified = True


def _filtrar_disponibilidad() -> bool:
    """Misma constante que la fase tratamiento (desactivada por defecto)."""
    return bool(getattr(comp_tratamiento, "FILTRAR_DISPONIBILIDAD", False))


def _nuevo_estado(items: list, nombre: str = "", telefono: str = "") -> dict:
    return {
        "v": VERSION_ESTADO,
        "items": items,
        "nombre": nombre,
        "telefono": telefono,
        "etapa": "resumen",
    }


# ── Carrito y precios ────────────────────────────────────────────────────────

def _item_desde_producto(producto: dict, cantidad: int) -> dict:
    calculo = calcular_item(
        producto.get("precio1"), cantidad,
        producto.get("tipo_promo"), producto.get("valor_promo"))
    return {
        "producto_id": producto.get("id"),
        "nombre": producto.get("nombre") or "Producto sin nombre",
        "cantidad": int(cantidad),
        "precio_original": calculo["precio_original"],
        "precio_unitario": calculo["precio_unitario"],
        "subtotal": calculo["subtotal"],
        "tipo_promo": calculo["tipo_promo"],
        "valor_promo": calculo["valor_promo"],
        "promo": calculo["promo"],
        "stock": producto.get("stock", 0),
        "oculto": producto.get("oculto", 0),
        "disponible": bool(producto.get("disponible")),
    }


def _recalcular_item(item: dict) -> None:
    calculo = calcular_item(
        item.get("precio_original"), item.get("cantidad"),
        item.get("tipo_promo"), item.get("valor_promo"))
    item["precio_unitario"] = calculo["precio_unitario"]
    item["subtotal"] = calculo["subtotal"]
    item["promo"] = calculo["promo"]


def _fusionar_items(existentes: list, nuevos: list) -> list:
    por_id = {item.get("producto_id"): item for item in existentes}
    for nuevo in nuevos:
        pid = nuevo.get("producto_id")
        actual = por_id.get(pid)
        if actual:
            actual["cantidad"] = int(actual.get("cantidad", 0)) + int(nuevo.get("cantidad", 1))
            _recalcular_item(actual)
        else:
            existentes.append(nuevo)
            por_id[pid] = nuevo
    return existentes


def _totales(items: list) -> tuple[float, float, float]:
    subtotal = round(sum(
        float(item.get("precio_original") or 0) * int(item.get("cantidad") or 0)
        for item in items), 2)
    total = round(sum(float(item.get("subtotal") or 0) for item in items), 2)
    descuento = round(max(0.0, subtotal - total), 2)
    return subtotal, descuento, total


async def _armar_carrito(seed: dict, previo: dict | None) -> tuple[dict, int]:
    productos = await cargar_productos(seed.get("items", []))
    omitidos = 0
    if _filtrar_disponibilidad():
        disponibles = [p for p in productos if p.get("disponible") and not p.get("oculto")]
        omitidos = len(productos) - len(disponibles)
        productos = disponibles

    nuevos = [_item_desde_producto(p, p.get("cantidad", 1)) for p in productos]
    if seed.get("modo") == "agregar" and previo and previo.get("items"):
        items = _fusionar_items(list(previo["items"]), nuevos)
        estado = _nuevo_estado(
            items, previo.get("nombre", ""), previo.get("telefono", ""))
    else:
        estado = _nuevo_estado(nuevos)
    return estado, omitidos


# ── Presentación ─────────────────────────────────────────────────────────────

def _resumen(estado: dict) -> str:
    items = estado.get("items") or []
    lineas = ["🛒 Resumen de tu pedido:"]
    for indice, item in enumerate(items, 1):
        linea = (f"{indice}. {_e(item.get('nombre'))} — cantidad: {item.get('cantidad')} "
                 f"— unitario: ${float(item.get('precio_unitario') or 0):.2f} "
                 f"— subtotal: ${float(item.get('subtotal') or 0):.2f}")
        if item.get("promo"):
            linea += f" ({_e(item['promo'])})"
        if float(item.get("precio_unitario") or 0) < float(item.get("precio_original") or 0):
            linea += f" — antes ${float(item.get('precio_original') or 0):.2f}"
        if not item.get("disponible"):
            linea += " — sin stock"
        lineas.append(linea)

    subtotal, descuento, total = _totales(items)
    lineas.extend([
        "",
        f"Subtotal: ${subtotal:.2f}",
        f"Descuento: -${descuento:.2f}",
        f"Total: ${total:.2f}",
    ])
    if any(not item.get("disponible") for item in items):
        lineas.append(
            "Hay productos sin stock; el vendedor verificará la disponibilidad al confirmar.")
    if estado.get("nombre"):
        lineas.append(f"Cliente: {_e(estado['nombre'])}")
    if estado.get("telefono"):
        lineas.append(f"Teléfono: {_e(estado['telefono'])}")
    return "\n".join(lineas)


def _prompt_por_etapa(estado: dict) -> str:
    etapa = estado.get("etapa", "resumen")
    if etapa == "nombre":
        return "¿Cuál es tu nombre completo?"
    if etapa == "telefono":
        return "¿Cuál es tu teléfono?"
    if etapa == "confirmar":
        return "¿Confirmas el pedido? (sí/no)"
    return _resumen(estado) + "\n\n" + INSTRUCCIONES_CARRITO


def _avanzar_datos(estado: dict):
    if not estado.get("nombre"):
        estado["etapa"] = "nombre"
        _guardar_estado(estado)
        return "¿Cuál es tu nombre completo?", "venta", []
    if not estado.get("telefono"):
        estado["etapa"] = "telefono"
        _guardar_estado(estado)
        return "¿Cuál es tu teléfono?", "venta", []
    estado["etapa"] = "confirmar"
    _guardar_estado(estado)
    return "¿Confirmas el pedido? (sí/no)", "venta", []


# ── Datos del cliente ────────────────────────────────────────────────────────

def _validar_nombre(mensaje: str) -> str | None:
    texto = str(mensaje or "").strip()
    coincidencia = re.match(r"(?:mi nombre es|me llamo)\s+(.+)", texto, re.I)
    if coincidencia:
        texto = coincidencia.group(1).strip()
    if not 2 <= len(texto) <= 80:
        return None
    plano = _normalizar(texto)
    if not plano or plano in _PALABRAS_NO_NOMBRE:
        return None
    if not re.fullmatch(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ' .-]+", texto):
        return None
    return texto


def _validar_telefono(mensaje: str) -> str | None:
    texto = str(mensaje or "").strip()
    coincidencia = re.match(
        r"(?:mi telefono es|mi teléfono es|mi numero es|mi número es|tel[eé]fono:?)\s*(.+)",
        texto, re.I)
    if coincidencia:
        texto = coincidencia.group(1).strip()
    digitos = re.sub(r"\D", "", texto)
    if 7 <= len(digitos) <= 15:
        return digitos
    return None


# ── Intenciones del carrito ──────────────────────────────────────────────────

def _es_continuar(mensaje: str) -> bool:
    plano = _normalizar(mensaje)
    return plano in {
        "continuar", "listo", "siguiente", "seguir", "ok", "dale", "si",
        "confirmar", "confirmo",
    }


def _es_confirmar(mensaje: str) -> bool:
    plano = _normalizar(mensaje)
    return plano in {
        "si", "confirmar", "confirmo", "continuar", "dale", "ok", "acepto",
        "listo", "correcto", "reintentar", "intenta de nuevo", "otra vez",
    }


def _es_no(mensaje: str) -> bool:
    return _normalizar(mensaje) in {"no", "no gracias", "todavia no", "aun no"}


def _es_cancelar(mensaje: str) -> bool:
    plano = _normalizar(mensaje)
    return plano in {
        "cancelar", "cancela", "cancelar pedido", "cancela el pedido",
        "anular", "anula", "no quiero", "no quiero comprar",
        "no quiero el pedido",
    }


def _quiere_agregar(mensaje: str) -> bool:
    plano = _normalizar(mensaje)
    if _RE_AGREGAR_TAMBIEN.search(plano):
        return True
    return any(frase in plano for frase in (
        "agregar otro producto", "agregar otro", "agregar algo", "agregar mas",
        "agregar más", "agregar producto", "agregar un producto",
        "anadir otro", "añadir otro", "anadir producto", "añadir producto",
        "otro producto", "otra cosa", "algo mas", "algo más",
        "mas productos", "más productos", "quiero agregar", "quiero anadir",
        "quiero añadir",
    ))


def _tokens_producto(nombre: str) -> set:
    return {
        token for token in _normalizar(nombre).split()
        if len(token) >= 4 and token not in _TOKENS_IGNORADOS and not token.isdigit()
    }


def _resolver_item(mensaje: str, items: list) -> int | None:
    plano = _normalizar(mensaje)
    indice = _RE_INDICE.search(plano)
    if indice:
        numero = int(indice.group(1)) - 1
        if 0 <= numero < len(items):
            return numero
        return None
    for patron, posicion in _RE_ORDINALES:
        if patron in plano and posicion < len(items):
            return posicion

    tokens = set(plano.split())
    coincidencias = []
    for posicion, item in enumerate(items):
        comunes = _tokens_producto(item.get("nombre", "")) & tokens
        if comunes:
            coincidencias.append((len(comunes), posicion))
    if coincidencias:
        coincidencias.sort(reverse=True)
        if len(coincidencias) == 1 or coincidencias[0][0] > coincidencias[1][0]:
            return coincidencias[0][1]
        return None
    if len(items) == 1:
        return 0
    return None


def _aplicar_comando_cantidad(mensaje: str, items: list) -> dict:
    plano = _normalizar(mensaje)
    if _RE_QUITAR.search(plano):
        operacion = "quitar"
    elif _RE_AGREGAR.search(plano):
        operacion = "agregar"
    elif _RE_BAJAR.search(plano):
        operacion = "bajar"
    elif _RE_PONER.search(plano):
        operacion = "poner"
    else:
        return {"tipo": "ninguno"}

    cantidad_match = _RE_CANTIDAD.search(plano)
    cantidad = int(cantidad_match.group(1)) if cantidad_match else None
    indice = _resolver_item(mensaje, items)
    if indice is None:
        return {
            "tipo": "pregunta",
            "mensaje": "¿De cuál producto? Dime el número o el nombre.",
        }

    item = items[indice]
    if operacion == "quitar":
        if cantidad is None or cantidad >= int(item.get("cantidad") or 0):
            items.pop(indice)
        else:
            item["cantidad"] = int(item["cantidad"]) - cantidad
            _recalcular_item(item)
    elif operacion == "agregar":
        item["cantidad"] = int(item.get("cantidad") or 0) + (cantidad or 1)
        _recalcular_item(item)
    elif operacion == "bajar":
        item["cantidad"] = int(item.get("cantidad") or 0) - (cantidad or 1)
        if item["cantidad"] <= 0:
            items.pop(indice)
        else:
            _recalcular_item(item)
    else:  # poner
        if cantidad is None:
            return {"tipo": "pregunta", "mensaje": "¿Qué cantidad quieres poner?"}
        if cantidad <= 0:
            items.pop(indice)
        else:
            item["cantidad"] = cantidad
            _recalcular_item(item)
    return {"tipo": "ok"}


# ── Transición a producto ────────────────────────────────────────────────────

def _handoff_producto(mensaje: str, historial: list):
    marcar_agregando()
    historial_limpio = ultimos_mensajes_texto(historial, HISTORIAL_TURNOS)
    try:
        respuesta, siguiente_fase, historial_producto = responder_producto(
            mensaje, historial_limpio)
        if siguiente_fase not in ("producto", "venta", "historial"):
            siguiente_fase = "producto"
        logger.info("Venta | handoff a producto | fase=%s", siguiente_fase)
        return respuesta, siguiente_fase, historial_producto
    except Exception as e:
        logger.error("Venta | falló el handoff a producto: %s", e, exc_info=True)
        return MENSAJE_PRODUCTO_FALLIDO, "producto", historial_limpio


# ── Confirmación ─────────────────────────────────────────────────────────────

def _confirmar(estado: dict):
    if not estado.get("nombre") or not estado.get("telefono"):
        return _avanzar_datos(estado)
    items = estado.get("items") or []
    if not items:
        return MENSAJE_CARRITO_VACIO, "venta", []
    subtotal, descuento, total = _totales(items)
    pin = _generar_pin()
    afiliado_id = _afiliado_id()
    try:
        resultado = asyncio.run(confirmar_pedido(
            items, subtotal, descuento, total, pin, afiliado_id))
    except Exception as e:
        # No se muestra el PIN: la transacción se revirtió.
        logger.error("Venta | falló la transacción de Turso: %s", e, exc_info=True)
        estado["etapa"] = "confirmar"
        _guardar_estado(estado)
        return MENSAJE_ERROR_TURSO, "venta", []

    factura_id = resultado.get("factura_id")
    mensaje_whatsapp = construir_mensaje(
        factura_id, pin, estado.get("nombre", ""), estado.get("telefono", ""),
        items, subtotal, descuento, total)
    url = construir_url(mensaje_whatsapp)
    respuesta = (
        "✅ Pedido registrado.\n\n"
        f"📋 N° de pedido: {factura_id}\n"
        f"🔑 Clave de verificación: {pin}\n\n"
        "Envía tu pedido por WhatsApp para que lo confirmemos:\n"
        f"{url}\n\n"
        "⚠️ Si no envías el mensaje, el pedido no será atendido."
    )
    logger.info("Venta | pedido confirmado | factura=%s | items=%d",
                factura_id, len(items))
    _limpiar_estado()
    return respuesta, "atencion", []


# ── Entrada pública ─────────────────────────────────────────────────────────

def responder(mensaje_usuario: str, historial: list):
    """
    Firma estándar de componente: (mensaje, historial) -> (respuesta, siguiente_fase, historial).

    - Consume `session['venta_seed']` en la primera llamada y arma el carrito.
    - En turnos siguientes procesa cambios de cantidad, datos del cliente y
      confirmación.
    - Al confirmar: `atencion`. Si pide agregar algo más: `producto`.
    """
    mensaje = (mensaje_usuario or "").strip()
    if menciona_producto_bloqueado(mensaje):
        logger.info("Venta | producto bloqueado solicitado por nombre")
        return "Ese producto no está disponible", "venta", []
    estado = _leer_estado()
    seed = consumir_seed()

    if _es_cancelar(mensaje):
        _limpiar_estado()
        return MENSAJE_CANCELADO, "atencion", []

    if seed is not None:
        try:
            estado, omitidos = asyncio.run(_armar_carrito(seed, estado))
        except Exception as e:
            logger.error("Venta | falló la carga del carrito: %s", e, exc_info=True)
            # Conserva la semilla para que el cliente pueda reintentar.
            preparar_venta(seed.get("items", []), modo=seed.get("modo", "nuevo"))
            return MENSAJE_ERROR_TURSO, "venta", []
        if not estado.get("items"):
            logger.info("Venta | carrito vacío tras la semilla")
            marcar_agregando()
            mensaje_vacio = MENSAJE_CARRITO_VACIO
            if omitidos:
                mensaje_vacio = (f"Quité {omitidos} producto(s) sin stock u ocultos. "
                                 + mensaje_vacio)
            return mensaje_vacio, "venta", []
        _guardar_estado(estado)
        respuesta = _prompt_por_etapa(estado)
        if omitidos:
            respuesta = (f"Quité {omitidos} producto(s) sin stock u ocultos.\n\n"
                         + respuesta)
        logger.info("Venta | carrito armado | items=%d | omitidos=%d",
                    len(estado["items"]), omitidos)
        return respuesta, "venta", []

    if not estado or not estado.get("items"):
        logger.info("Venta | sin pedido en curso")
        marcar_agregando()
        return MENSAJE_SIN_PEDIDO, "producto", []

    if _quiere_agregar(mensaje):
        _guardar_estado(estado)
        respuesta_producto, fase_producto, historial_producto = _handoff_producto(
            mensaje, historial)
        seed = consumir_seed()
        if seed and seed.get("items"):
            try:
                estado, omitidos = asyncio.run(_armar_carrito(seed, estado))
            except Exception as e:
                logger.error("Venta | falló el agregado al carrito: %s", e, exc_info=True)
                return MENSAJE_ERROR_TURSO, "venta", []
            if estado.get("items"):
                _guardar_estado(estado)
                respuesta = _prompt_por_etapa(estado)
                if omitidos:
                    respuesta = (f"Quité {omitidos} producto(s) sin stock u ocultos.\n\n"
                                 + respuesta)
                return respuesta, "venta", []
        return respuesta_producto, fase_producto, historial_producto

    comando = _aplicar_comando_cantidad(mensaje, estado["items"])
    if comando["tipo"] == "pregunta":
        _guardar_estado(estado)
        return comando["mensaje"], "venta", []
    if comando["tipo"] == "ok":
        if not estado["items"]:
            estado["etapa"] = "resumen"
            _guardar_estado(estado)
            marcar_agregando()
            return (MENSAJE_CARRITO_VACIO + " Si lo prefieres, dime «cancelar»."), "venta", []
        _guardar_estado(estado)
        return _prompt_por_etapa(estado), "venta", []

    if _es_cancelar(mensaje):
        _limpiar_estado()
        return MENSAJE_CANCELADO, "atencion", []

    etapa = estado.get("etapa", "resumen")
    if etapa == "resumen":
        if _es_continuar(mensaje) or _es_confirmar(mensaje):
            return _avanzar_datos(estado)
        return _prompt_por_etapa(estado), "venta", []

    if etapa == "nombre":
        nombre = _validar_nombre(mensaje)
        if not nombre:
            return "Necesito tu nombre completo para continuar. ¿Cómo te llamas?", \
                "venta", []
        estado["nombre"] = nombre
        estado["etapa"] = "telefono"
        _guardar_estado(estado)
        return "¿Cuál es tu teléfono?", "venta", []

    if etapa == "telefono":
        telefono = _validar_telefono(mensaje)
        if not telefono:
            return "Necesito un teléfono válido (7 a 15 dígitos). ¿Cuál es tu teléfono?", \
                "venta", []
        estado["telefono"] = telefono
        estado["etapa"] = "confirmar"
        _guardar_estado(estado)
        return "¿Confirmas el pedido? (sí/no)", "venta", []

    if etapa == "confirmar":
        if _es_confirmar(mensaje):
            return _confirmar(estado)
        if _es_no(mensaje):
            estado["etapa"] = "resumen"
            _guardar_estado(estado)
            return _prompt_por_etapa(estado), "venta", []
        return _resumen(estado) + "\n\n¿Confirmas el pedido? (sí/no)", "venta", []

    return _prompt_por_etapa(estado), "venta", []
