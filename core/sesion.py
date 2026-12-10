"""
sesion.py — Compactación del estado conversacional para la cookie de Flask.

La cookie firmada tiene un límite práctico de ~4 KB. El historial completo
(incluidos los prompts de fase y los JSON internos de clasificación) no cabe y,
cuando el navegador rechaza el Set-Cookie, el servidor sigue trabajando con el
estado anterior. Este módulo deja en la sesión solo:

- los últimos `HISTORIAL_TURNOS` turnos de texto (user/assistant),
- un único mensaje system con el marcador `__salus_estado__`.

Los prompts de fase se reinyectan en cada componente; nunca se guardan.
"""
import json

from core.config import HISTORIAL_TURNOS

MARCADOR_ESTADO = "__salus_estado__"

# Recorte por mensaje: suficiente para una respuesta comercial con enlace,
# pero evita que un texto largo vuelva a llenar la cookie.
MAX_CARACTERES_MENSAJE = 300


def _texto_assistant(contenido: str) -> str:
    """Convierte el JSON interno de atención/asesoría en su respuesta visible."""
    try:
        datos = json.loads(contenido)
    except (ValueError, TypeError):
        return contenido
    if isinstance(datos, dict) and "respuesta" in datos:
        return str(datos["respuesta"])
    return contenido


def compactar_historial(historial: list, turnos: int = HISTORIAL_TURNOS) -> list:
    """
    Devuelve una versión compacta del historial:
      - descarta todos los system salvo el último `__salus_estado__`;
      - convierte JSON de clasificación a texto;
      - conserva los últimos `turnos*2` mensajes user/assistant;
      - recorta cada mensaje a MAX_CARACTERES_MENSAJE.

    Es idempotente y se usa tanto al leer como al escribir la sesión.
    """
    if not historial:
        return []

    estado = None
    textos = []
    for mensaje in historial:
        if not isinstance(mensaje, dict):
            continue
        rol = mensaje.get("role")
        contenido = mensaje.get("content", "") or ""
        if rol == "system":
            if isinstance(contenido, str) and contenido.startswith(MARCADOR_ESTADO):
                estado = {"role": "system", "content": contenido}
            continue
        if rol not in ("user", "assistant"):
            continue
        if rol == "assistant":
            contenido = _texto_assistant(contenido)
        contenido = str(contenido).strip()
        if not contenido:
            continue
        if len(contenido) > MAX_CARACTERES_MENSAJE:
            contenido = contenido[:MAX_CARACTERES_MENSAJE].rstrip() + "…"
        textos.append({"role": rol, "content": contenido})

    limite = max(0, turnos) * 2
    textos = textos[-limite:] if limite else []
    if estado:
        textos.append(estado)
    return textos
