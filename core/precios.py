"""Control determinista de precios mostrados al cliente.

Todo precio que aparezca con símbolo de moneda debe existir en la ficha del
producto mencionado. Si el LLM inventa un precio, se reemplaza por el precio
real del catálogo o se elimina antes de enviar la respuesta.
"""
import re

_RE_PRECIO = re.compile(
    r"(?<!\w)(?:\$|€)\s*(\d+(?:[.,]\d{1,2})?)"
    r"|(\d+(?:[.,]\d{1,2})?)\s*(?:\$|€)")


def _numero(texto: str) -> float | None:
    limpio = (texto or "").strip().replace(" ", "")
    if not limpio:
        return None
    if "," in limpio and "." in limpio:
        if limpio.rfind(",") > limpio.rfind("."):
            limpio = limpio.replace(".", "").replace(",", ".")
        else:
            limpio = limpio.replace(",", "")
    elif "," in limpio:
        entero, decimal = limpio.rsplit(",", 1)
        limpio = entero.replace(",", "") + ("." + decimal if len(decimal) <= 2 else "")
    elif "." in limpio:
        entero, decimal = limpio.rsplit(".", 1)
        if len(decimal) > 2:
            limpio = entero.replace(".", "") + decimal
    try:
        return round(float(limpio), 2)
    except ValueError:
        return None


def precio_numerico(producto: dict) -> float | None:
    return _numero(str(producto.get("precio") or ""))


def _precios_permitidos(productos: list) -> set[float]:
    permitidos = set()
    for producto in productos or []:
        for campo in ("precio", "precio_original"):
            valor = _numero(str(producto.get(campo) or ""))
            if valor is not None:
                permitidos.add(valor)
    return permitidos


def corregir_precios(texto: str, productos: list,
                     mencionados: list | None = None) -> str:
    """
    Corrige los precios inventados.

    `mencionados` son los productos del catálogo que el texto nombra. Si no se
    pasa, se intenta identificar por nombre/slug. Si no hay producto de
    referencia, el precio inventado se elimina.
    """
    texto = texto or ""
    productos = productos or []
    permitidos = _precios_permitidos(productos)
    if mencionados is None:
        mencionados = []
        plano = texto.lower()
        for producto in productos:
            nombre = str(producto.get("nombre") or "").lower().strip()
            slug = str(producto.get("enlace") or "").rstrip("/").split("/")[-1].lower()
            if (nombre and nombre in plano) or (slug and slug in plano):
                mencionados.append(producto)
    if mencionados:
        resueltos = []
        for item in mencionados:
            if isinstance(item, dict):
                resueltos.append(item)
                continue
            for producto in productos:
                if str(producto.get("nombre") or "") == str(item):
                    resueltos.append(producto)
                    break
        mencionados = resueltos
    objetivo = mencionados[0] if mencionados else (
        productos[0] if len(productos) == 1 else None)
    precio_objetivo = str(objetivo.get("precio") or "") if objetivo else ""

    def reemplazo(match):
        valor = _numero(match.group(1) or match.group(2) or "")
        if valor is None:
            return ""
        if valor in permitidos:
            return match.group(0)
        if precio_objetivo:
            return precio_objetivo
        return ""

    limpio = _RE_PRECIO.sub(reemplazo, texto)
    limpio = re.sub(r"[ \t]{2,}", " ", limpio)
    limpio = re.sub(r"\s+([,.;!?])", r"\1", limpio)
    return limpio.strip()
