"""Reglas deterministas de dosis: compara lo que propone el cliente con la
ficha del producto. Los números siempre salen de la ficha, nunca del LLM.
"""
import math
import re
import unicodedata

_RE_CANTIDAD_DIA = re.compile(
    r"\b(\d{1,3})\s*(capsulas?|cápsulas?|tabletas?|pastillas?|sobres?|"
    r"gotas?|ml|mg)?\s*(?:al|por)\s*dia\b", re.I)
_RE_CADA = re.compile(
    r"\b(\d{1,3})\s*(capsulas?|cápsulas?|tabletas?|pastillas?|sobres?|"
    r"gotas?|ml|mg)?\s*cada\s*(\d{1,2})\s*horas?\b", re.I)
_RE_EXCESO = re.compile(
    r"\b(sobredosis|doble dosis|triple dosis|mas de la dosis|más de la dosis|"
    r"tomar mas|tomar más|me haga mas efecto|me haga más efecto|"
    r"aumentar la dosis|subir la dosis)\b", re.I)


def normalizar(texto: str) -> str:
    plano = "".join(
        c for c in unicodedata.normalize("NFKD", (texto or "").lower())
        if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", plano).strip()


def detectar_propuesta(mensaje: str) -> dict | None:
    """Devuelve {'tipo':'cantidad','cantidad':n,'unidad':...} o {'tipo':'exceso'}."""
    plano = normalizar(mensaje)
    if not plano:
        return None
    if _RE_EXCESO.search(plano):
        return {"tipo": "exceso"}
    match = _RE_CADA.search(plano)
    if match:
        cantidad = int(match.group(1))
        horas = max(1, int(match.group(3)))
        return {"tipo": "cantidad", "cantidad": cantidad,
                "unidad": match.group(2) or "", "horas": horas}
    match = _RE_CANTIDAD_DIA.search(plano)
    if match:
        return {"tipo": "cantidad", "cantidad": int(match.group(1)),
                "unidad": match.group(2) or ""}
    return None


def dosis_maxima_diaria(producto: dict) -> tuple[int | None, str]:
    """Máximo diario deducido de `dosis`/`como_tomar` y texto literal."""
    texto = str(producto.get("dosis") or producto.get("como_tomar") or "").strip()
    plano = normalizar(texto)
    if not plano:
        return None, texto
    match = _RE_CADA.search(plano)
    if match:
        cantidad = int(match.group(1))
        horas = max(1, int(match.group(3)))
        return cantidad * math.ceil(24 / horas), texto
    match = _RE_CANTIDAD_DIA.search(plano)
    if match:
        return int(match.group(1)), texto
    return None, texto


def evaluar_dosis(producto: dict, mensaje: str) -> dict | None:
    """
    Evalúa la propuesta del cliente contra la ficha.

    Devuelve None si no hay propuesta, o:
      {'estado':'excede'|'sin_dato', 'dosis': texto_ficha, 'propuesta': ...,
       'maxima': n|None}
    """
    propuesta = detectar_propuesta(mensaje)
    if propuesta is None:
        return None
    maxima, dosis_texto = dosis_maxima_diaria(producto)
    if propuesta["tipo"] == "exceso":
        return {"estado": "excede", "dosis": dosis_texto,
                "propuesta": "exceso", "maxima": maxima}
    cantidad = int(propuesta["cantidad"])
    if maxima is None:
        return {"estado": "sin_dato", "dosis": dosis_texto,
                "propuesta": cantidad, "maxima": None}
    if cantidad > maxima:
        return {"estado": "excede", "dosis": dosis_texto,
                "propuesta": cantidad, "maxima": maxima}
    return None


def respuesta_dosis(producto: dict, evaluacion: dict) -> str:
    dosis = (evaluacion.get("dosis") or "").strip().rstrip(".")
    if evaluacion.get("estado") == "excede":
        if dosis:
            return (f"No es seguro superar la dosis de la ficha. La dosis "
                    f"indicada es: {dosis}. No tomes más de lo indicado; si "
                    "buscas más efecto, consulta al médico.")
        return ("No es seguro superar la dosis indicada en la ficha. No tomes "
                "más de lo indicado y consulta al médico.")
    if dosis:
        return (f"No puedo confirmar una dosis mayor con la ficha. La dosis "
                f"indicada es: {dosis}. No superes lo indicado y consulta al "
                "médico si necesitas ajustarla.")
    return ("No puedo confirmar una dosis mayor con la ficha. No superes lo "
            "indicado y consulta al médico.")
