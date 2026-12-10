"""
whatsapp.py — Mensaje y enlace de WhatsApp del checkout web.

Réplica el formato del checkout de la tienda
(`naturesgreen/carrito/carrito.js`): mismo número, misma base de URL y mismo
mensaje con N° de pedido y PIN. Se agregan nombre y teléfono del cliente,
que SALUS solicita antes de confirmar.
"""
from urllib.parse import quote

WHATSAPP_BASE = "https://api.whatsapp.com/send/"
WHATSAPP_NUMERO = "593963379526"


def _dinero(valor) -> str:
    try:
        return f"${float(valor):.2f}"
    except (TypeError, ValueError):
        return "$0.00"


def construir_mensaje(factura_id: str, pin: str, nombre: str, telefono: str,
                      items: list[dict], subtotal: float, descuento: float,
                      total: float) -> str:
    lineas = []
    for item in items:
        lineas.append(
            f"• {item.get('nombre', 'Producto')} x{item.get('cantidad', 1)} "
            f"— {_dinero(item.get('subtotal'))}")
    productos = "\n".join(lineas)

    totales = f"💰 Total a pagar: {_dinero(total)}"
    if descuento > 0:
        totales = (f"Subtotal: {_dinero(subtotal)}\n"
                   f"🎁 Descuento Promo: -{_dinero(descuento)}\n"
                   f"{totales}")

    return (
        "🌿 ¡Hola Nature's Green!\n"
        "Quiero confirmar mi pedido.\n\n"
        f"👤 Cliente: {nombre}\n"
        f"📞 Teléfono: {telefono}\n"
        f"📋 N° de pedido: {factura_id}\n"
        f"🔑 Clave de verificación: *{pin}*\n\n"
        f"🛒 Productos:\n{productos}\n\n"
        f"{totales}"
    )


def construir_url(mensaje: str) -> str:
    """Misma base y número que la tienda; `quote` imita encodeURIComponent."""
    texto = quote(str(mensaje or ""), safe="!*'()")
    return (f"{WHATSAPP_BASE}?phone={WHATSAPP_NUMERO}&text={texto}"
            "&type=phone_number&app_absent=0")
