"""
preparacion.py — Semilla de la fase venta.

Las fases `tratamiento` y `producto` no construyen el carrito: solo dejan una
semilla compacta en `session['venta_seed']` con los productos elegidos. La
fase `venta` consume esa semilla, consulta precios/promos actuales en Turso y
arma el carrito definitivo.

La semilla NUNCA contiene datos de salud: solo referencias de producto
(`producto_id`, `slug` o `nombre`) y cantidades.
"""
from flask import session

CLAVE_SEED = "venta_seed"
CLAVE_AGREGANDO = "venta_agregando"
VERSION_SEED = 1


def _item_limpio(item) -> dict | None:
    if not isinstance(item, dict):
        return None
    try:
        cantidad = int(item.get("cantidad", 1) or 1)
    except (TypeError, ValueError):
        cantidad = 1
    if cantidad < 1:
        cantidad = 1

    limpio = {"cantidad": cantidad}
    producto_id = item.get("producto_id")
    if producto_id is not None:
        try:
            limpio["producto_id"] = int(producto_id)
        except (TypeError, ValueError):
            return None
    slug = str(item.get("slug") or "").strip()
    nombre = str(item.get("nombre") or "").strip()
    if slug:
        limpio["slug"] = slug
    if nombre:
        limpio["nombre"] = nombre
    if "producto_id" not in limpio and not slug and not nombre:
        return None
    return limpio


def preparar_venta(items, modo: str | None = None) -> None:
    """
    Deja la semilla para que `venta.responder` arme el carrito.

    `modo`:
    - "nuevo": reemplaza cualquier carrito anterior (entrada desde tratamiento).
    - "agregar": suma los productos al carrito existente (entrada desde
      producto cuando el cliente pidió agregar algo más).
    - None: usa "agregar" si `venta` marcó `CLAVE_AGREGANDO`; si no, "nuevo".
    """
    if modo is None:
        modo = "agregar" if session.pop(CLAVE_AGREGANDO, False) else "nuevo"
    if modo not in ("nuevo", "agregar"):
        modo = "nuevo"

    limpios = []
    for item in items or []:
        limpio = _item_limpio(item)
        if limpio:
            limpios.append(limpio)

    session[CLAVE_SEED] = {
        "v": VERSION_SEED,
        "modo": modo,
        "items": limpios,
    }
    session.modified = True


def marcar_agregando() -> None:
    """Marca que la próxima venta debe sumarse al carrito actual."""
    session[CLAVE_AGREGANDO] = True
    session.modified = True


def consumir_seed() -> dict | None:
    """Consume y valida la semilla. Devuelve None si no hay o es inválida."""
    datos = session.pop(CLAVE_SEED, None)
    if not isinstance(datos, dict) or datos.get("v") != VERSION_SEED:
        return None
    modo = datos.get("modo")
    if modo not in ("nuevo", "agregar"):
        modo = "nuevo"
    items = datos.get("items")
    if not isinstance(items, list):
        items = []
    return {"modo": modo, "items": items}


def limpiar_semilla() -> None:
    session.pop(CLAVE_SEED, None)
    session.pop(CLAVE_AGREGANDO, None)
