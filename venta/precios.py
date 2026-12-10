"""
precios.py — Cálculo de precios y promociones de la fase venta.

Replica la regla del checkout de la tienda (`carrito/carrito.js`):
- La promo se resuelve por producto con `MIN(tipo_promo)` y
  `MIN(valor_promo)` sobre `producto_categoria` (lo hace `venta/database.py`).
- 2x1 con `valor_promo > 0`: cada par cuesta `valor_promo`; la unidad impar
  paga `precio1`. Sin `valor_promo` (vacío/0): 2x1 clásico (lleva 2, paga 1).
- `descuento_pct`: `precio1 - precio1 * valor / 100`.
- `descuento_fijo`: `precio1 - valor`.
- `precio_especial`: `valor` si es > 0; si no, `precio1`.
- Si la promo es inválida (tipo desconocido, valor nulo/NaN, valor negativo),
  se usa el precio original.

`precio_unitario` es el precio final por unidad para `factura_items`
(para 2x1 es el precio original, igual que la tienda). `subtotal` aplica la
regla del par cuando corresponde.
"""
import math


def _numero(valor) -> float | None:
    try:
        numero = float(valor)
    except (TypeError, ValueError):
        return None
    if math.isnan(numero) or math.isinf(numero):
        return None
    return numero


def _redondear(valor: float) -> float:
    return round(float(valor) + 1e-9, 2)


def calcular_item(precio1, cantidad, tipo_promo=None, valor_promo=None) -> dict:
    """
    Devuelve:
    {
      "precio_original": float,
      "precio_unitario": float,
      "subtotal": float,
      "tipo_promo": str | None,
      "valor_promo": float | None,
      "promo": str
    }
    """
    original = _numero(precio1)
    if original is None or original < 0:
        original = 0.0
    try:
        cantidad = int(cantidad)
    except (TypeError, ValueError):
        cantidad = 0
    if cantidad < 0:
        cantidad = 0

    tipo = str(tipo_promo or "").strip().lower()
    valor = _numero(valor_promo)

    if tipo not in ("2x1", "descuento_pct", "descuento_fijo", "precio_especial"):
        tipo = ""
    if not tipo:
        return {
            "precio_original": _redondear(original),
            "precio_unitario": _redondear(original),
            "subtotal": _redondear(original * cantidad),
            "tipo_promo": None,
            "valor_promo": None,
            "promo": "",
        }

    # Promo incompleta o inválida: precio original.
    if tipo != "2x1" and (valor is None or valor < 0):
        return {
            "precio_original": _redondear(original),
            "precio_unitario": _redondear(original),
            "subtotal": _redondear(original * cantidad),
            "tipo_promo": None,
            "valor_promo": None,
            "promo": "",
        }

    if tipo == "2x1":
        precio_unitario = original
        par = valor if valor is not None and valor > 0 else None
        pares = cantidad // 2
        resto = cantidad % 2
        if par is not None:
            subtotal = pares * par + resto * original
            promo = f"2x1 a ${_redondear(par):.2f}"
        else:
            subtotal = (pares + resto) * original
            promo = "2x1"
    elif tipo == "descuento_pct":
        # valor 0 = sin descuento; >100 se acota a 100%.
        porcentaje = min(valor, 100.0)
        precio_unitario = max(0.0, original - (original * porcentaje / 100.0))
        subtotal = precio_unitario * cantidad
        promo = f"-{porcentaje:g}%"
    elif tipo == "descuento_fijo":
        precio_unitario = max(0.0, original - valor)
        subtotal = precio_unitario * cantidad
        promo = f"-${_redondear(valor):.2f}"
    else:  # precio_especial
        if valor is None or valor <= 0:
            return {
                "precio_original": _redondear(original),
                "precio_unitario": _redondear(original),
                "subtotal": _redondear(original * cantidad),
                "tipo_promo": None,
                "valor_promo": None,
                "promo": "",
            }
        precio_unitario = valor
        subtotal = valor * cantidad
        promo = f"precio especial ${_redondear(valor):.2f}"

    return {
        "precio_original": _redondear(original),
        "precio_unitario": _redondear(precio_unitario),
        "subtotal": _redondear(subtotal),
        "tipo_promo": tipo,
        "valor_promo": valor,
        "promo": promo,
    }
