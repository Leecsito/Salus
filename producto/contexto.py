"""
contexto.py — Contexto conversacional para el componente producto.

Convierte el historial de sesión (formato OpenAI) en un transcript plano de
los últimos N turnos, para que el extractor y el vendedor puedan resolver
referencias como "ese", "el otro", "y bueno?" o "y solo tienen ese?".

El historial que llega ya viene compactado por `core.sesion`; aquí solo se
elimina el mensaje de estado y se formatea. Los prompts de fase y los JSON
internos de clasificación no forman parte del contexto.
"""
from core.sesion import compactar_historial


def ultimos_mensajes_texto(historial: list, turnos: int) -> list:
    """Últimos mensajes user/assistant, sin system ni estado, ya normalizados."""
    return [m for m in compactar_historial(historial, turnos)
            if m.get("role") in ("user", "assistant")]


def formatear_contexto(historial: list, turnos: int) -> str:
    """
    Devuelve un transcript plano con los últimos `turnos` intercambios.
    Si no hay mensajes utilizables, devuelve cadena vacía.
    """
    mensajes = ultimos_mensajes_texto(historial, turnos)
    lineas = []
    for mensaje in mensajes:
        prefijo = "Bot: " if mensaje["role"] == "assistant" else "Cliente: "
        lineas.append(prefijo + mensaje["content"])
    return "\n".join(lineas)
