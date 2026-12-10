"""
necesidades.py — Detección local de necesidades concretas.

Se usa en atención y asesoría para decidir si el cliente ya expresó un
síntoma/uso concreto y corresponde consultar el catálogo en producto, en
lugar de redactar una recomendación o volver a preguntar síntomas.
"""
import re
import unicodedata

# Raíces normalizadas (sin tildes) de necesidades frecuentes. Se comparan
# como subcadenas para cubrir variantes ("estrés", "estresado", "dolores").
NECESIDADES = (
    "estres", "ansiedad", "ansios", "dormir", "insomnio", "sueno",
    "dolor", "duele", "migrana", "cabeza", "inflamacion", "prostata",
    "gastritis", "acidez", "reflujo", "tos", "resfriado", "gripe",
    "garganta", "cansancio", "energia", "digestion", "estrenimiento",
    "diarrea", "alergia", "acne", "piel", "cabello", "unas", "defensas",
    "circulacion", "presion", "colesterol", "azucar", "menopausia",
    "periodo", "regla", "higado", "rinon", "resaca", "animo", "muscular",
    "articular", "articulaciones", "huesos", "peso", "adelgazar", "detox",
    "colon", "hemorroides", "varices", "celulitis", "memoria",
    "concentracion",
)

_SOLICITUD = (
    "que tienen para", "que hay para", "tienen algo para", "algo para",
    "que me recomiendan para", "que me recomiendas para",
    "recomiendame algo para", "necesito algo para", "busco algo para",
    "para el", "para la", "para dormir", "para el estres",
)

_PREFIJOS = (
    "solo", "tengo", "sufro", "estoy", "necesito", "me siento",
    "me duele", "ando",
)

_EXCLUIR = ("tratamiento", "plan", "protocolo", "historial", "comprar",
            "pagar", "pedido", "carrito")


def _tiene_exclusion(plano: str) -> bool:
    return any(re.search(rf"\b{re.escape(palabra)}\b", plano)
               for palabra in _EXCLUIR)


def normalizar(texto: str) -> str:
    """Minúsculas, sin tildes y con espacios simples."""
    plano = "".join(c for c in unicodedata.normalize("NFKD", (texto or "").lower())
                    if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", plano).strip()


def detectar_necesidad(mensaje: str) -> str:
    """Devuelve la primera necesidad concreta encontrada o ""."""
    plano = normalizar(mensaje)
    if not plano:
        return ""
    for necesidad in NECESIDADES:
        if necesidad in plano:
            return necesidad
    return ""


def pide_producto_para_necesidad(mensaje: str) -> bool:
    """
    True si el mensaje expresa una necesidad concreta y pide algo para ella.
    Los pedidos de tratamiento/compra quedan fuera para que sigan su flujo.
    """
    plano = normalizar(mensaje)
    if not plano or _tiene_exclusion(plano):
        return False
    if not detectar_necesidad(plano):
        return False
    if any(solicitud in plano for solicitud in _SOLICITUD):
        return True
    palabras = plano.split()
    if len(palabras) <= 2:
        return True
    if len(palabras) <= 5 and any(prefijo in plano for prefijo in _PREFIJOS):
        return True
    return False


def tiene_necesidad_concreta(mensaje: str) -> bool:
    """True si el mensaje ya nombra una necesidad, sin exigir un pedido."""
    plano = normalizar(mensaje)
    return bool(plano and not _tiene_exclusion(plano) and detectar_necesidad(plano))


def historial_tiene_necesidad(historial: list) -> bool:
    """True si algún mensaje del cliente en el historial ya trae una necesidad."""
    for mensaje in reversed(historial or []):
        if mensaje.get("role") != "user":
            continue
        contenido = mensaje.get("content", "") or ""
        plano = normalizar(contenido)
        if _tiene_exclusion(plano):
            continue
        if detectar_necesidad(contenido):
            return True
    return False
