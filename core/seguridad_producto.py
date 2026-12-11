"""Bloqueo determinista de productos retirados (por ID y por nombre)."""
import unicodedata

from core.config import PRODUCTOS_BLOQUEADOS, PRODUCTOS_BLOQUEADOS_NOMBRES


def normalizar(texto: str) -> str:
    plano = "".join(
        c for c in unicodedata.normalize("NFKD", (texto or "").lower())
        if not unicodedata.combining(c))
    return " ".join(plano.split())


def es_producto_bloqueado(producto) -> bool:
    if producto is None:
        return False
    if isinstance(producto, bool):
        return False
    if isinstance(producto, int):
        return producto in PRODUCTOS_BLOQUEADOS
    if isinstance(producto, str):
        nombre = normalizar(producto)
        return any(n in nombre for n in PRODUCTOS_BLOQUEADOS_NOMBRES)
    if not isinstance(producto, dict):
        return False
    for clave in ("id", "producto_id", "_kb_producto_id"):
        try:
            valor = int(producto.get(clave))
        except (TypeError, ValueError):
            continue
        if valor in PRODUCTOS_BLOQUEADOS:
            return True
    nombre = normalizar(str(producto.get("nombre") or ""))
    return any(n in nombre for n in PRODUCTOS_BLOQUEADOS_NOMBRES)


def filtrar_no_bloqueados(productos: list) -> list:
    return [p for p in (productos or []) if not es_producto_bloqueado(p)]


def menciona_producto_bloqueado(mensaje: str) -> bool:
    plano = normalizar(mensaje)
    return any(n in plano for n in PRODUCTOS_BLOQUEADOS_NOMBRES)
