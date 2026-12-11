"""
asesoria.py — Componente de asesoría de salud de SALUS.

Responsabilidad: mantener la conversación con el cliente para diagnosticar
su necesidad y recomendar un tipo de producto específico.
"""
import json
import logging
import asyncio
from core.config import HISTORIAL_TURNOS
from core.groq_cliente import es_error_json, llamar_groq
from core.logs import recortar
from core.necesidades import (tiene_necesidad_concreta,
                              historial_tiene_necesidad)
from core.kb import pide_tratamiento
from core.seguridad_dosis import detectar_propuesta
from core.seguridad_producto import menciona_producto_bloqueado
from core.seguridad_edad import (advertencia_edad, detectar_edad,
                                 filtrar_productos_por_edad,
                                 mensaje_sin_producto_edad)
from producto.contexto import ultimos_mensajes_texto
from producto.producto import responder as responder_producto
from producto import kb as comp_kb

logger = logging.getLogger("salus.asesoria")

TRANSICION_HISTORIAL = ("Claro, para recomendarte un tratamiento primero necesito revisar "
                        "tus antecedentes de salud. Empecemos por tu historial clínico.")

MENSAJE_PRODUCTO_FALLIDO = ("No pude consultar el catálogo en este momento. "
                            "¿Quieres intentar de nuevo?")


def _handoff_producto(mensaje_usuario: str, historial: list):
    """Pasa a producto y devuelve SOLO su respuesta, sin la recomendación previa."""
    historial_limpio = ultimos_mensajes_texto(historial, HISTORIAL_TURNOS)
    try:
        resultado, siguiente_fase, historial_producto = responder_producto(
            mensaje_usuario, historial_limpio)
        if siguiente_fase not in ("producto", "venta", "historial"):
            siguiente_fase = "producto"
        logger.info("Asesoría | handoff a producto | fase=%s | respuesta=%r",
                    siguiente_fase, recortar(resultado, 200))
        return resultado, siguiente_fase, historial_producto
    except Exception as e:
        logger.error("Asesoría | falló la búsqueda al pasar a producto: %s", e, exc_info=True)
        return MENSAJE_PRODUCTO_FALLIDO, "producto", historial_limpio

PROMPT_SISTEMA = """Eres el asesor de salud naturista de Nature's Green.
Tu único objetivo aquí es indagar cuando el cliente NO ha expresado una necesidad concreta. Si el cliente ya dijo qué necesita (estrés, dormir, dolor, etc.), no preguntes síntomas: el sistema pasará directo al catálogo.

Reglas:
- Haz preguntas amables y cortas (máximo 2 oraciones) solo si falta contexto.
- PROHIBIDO nombrar o recomendar tés, infusiones, remedios caseros, marcas, productos concretos, dosis o beneficios antes de consultar el catálogo. No digas "te recomiendo..." ni "revisaré el stock".
- Cuando ya tengas suficiente contexto, usa "estado": "producto_encontrado" y en "producto_sugerido" pon una familia o ingrediente interno (ej. "valeriana", "pasiflora", "colágeno"); la respuesta visible la generará el catálogo, no tú.
- La respuesta debe seguir estrictamente este JSON:
  {"respuesta": "Lo que dices al cliente", "estado": "consultando | producto_encontrado", "producto_sugerido": "familia o ingrediente si estado es producto_encontrado"}
- "estado" debe ser "consultando" mientras indagas.
- Cambia "estado" a "producto_encontrado" solo cuando ya sepas qué familia consultar. En ese caso la "respuesta" debe ser una transición breve, sin recomendar ni nombrar productos.
- Ejemplo: si el cliente pide algo para el estrés, la ansiedad o el insomnio, "producto_sugerido" puede ser "valeriana", "pasiflora" o "melatonina".
"""

def responder(mensaje_usuario: str, historial: list):
    """
    Firma estándar de componente: (mensaje, historial) -> (respuesta, siguiente_fase, historial).

    - Si ya hay una necesidad concreta (en el mensaje o en el historial), pasa
      directo a producto sin preguntar síntomas.
    - Si el asesor confirma "producto_encontrado", ejecuta la búsqueda y
      devuelve SOLO la respuesta de producto, nunca la recomendación previa.
    - En cualquier otro caso permanece en "asesoria" conservando el historial.
    """
    if menciona_producto_bloqueado(mensaje_usuario):
        logger.info("Asesoría | producto bloqueado solicitado por nombre")
        return "Ese producto no está disponible", "producto", historial

    # Regla de negocio: un tratamiento siempre pasa primero por el historial
    # clínico. El guard central de flujo.py vuelve a validar el intake.
    if pide_tratamiento(mensaje_usuario):
        logger.info("Asesoría | pidió tratamiento → historial clínico | user=%r",
                    recortar(mensaje_usuario))
        return TRANSICION_HISTORIAL, "historial", []

    # Pregunta de dosis/sobredosis: el catálogo debe citar la ficha, no el LLM.
    if detectar_propuesta(mensaje_usuario):
        logger.info("Asesoría | pregunta de dosis → handoff a producto | user=%r",
                    recortar(mensaje_usuario))
        return _handoff_producto(mensaje_usuario, historial)

    # Condiciones que la KB sí reconoce pero que el léxico anterior no cubre
    # (p. ej. "tengo ardor"): se muestran productos sin volver a preguntar.
    if (comp_kb.KB_BUSQUEDA and not tiene_necesidad_concreta(mensaje_usuario)
            and not historial_tiene_necesidad(historial)):
        try:
            productos_kb, condiciones_kb = asyncio.run(
                comp_kb.buscar_por_kb(mensaje_usuario))
        except Exception as e:
            logger.warning("Asesoría | falló la búsqueda KB (%s)", e)
            productos_kb, condiciones_kb = [], []
        if productos_kb:
            edad = detectar_edad(mensaje_usuario)
            aviso_edad = ""
            if edad is not None:
                aptos, sin_dato, _ = filtrar_productos_por_edad(
                    productos_kb, mensaje_usuario)
                if aptos:
                    productos_kb = aptos
                    if sin_dato:
                        aviso_edad = advertencia_edad(edad)
                elif sin_dato:
                    productos_kb = sin_dato
                    aviso_edad = advertencia_edad(edad)
                else:
                    logger.info("Asesoría | sin productos aptos para edad=%s", edad)
                    return mensaje_sin_producto_edad(edad), "asesoria", historial
            respuesta_kb = comp_kb.formatear_recomendacion(
                productos_kb, condiciones_kb, maximo=3)
            if aviso_edad:
                respuesta_kb = f"{respuesta_kb}\n\n{aviso_edad}"
            logger.info("Asesoría | KB %s → %d producto(s)",
                        [c["nombre"] for c in condiciones_kb[:3]],
                        len(productos_kb))
            return respuesta_kb, "asesoria", historial

    # Necesidad concreta ya expresada: no volver a preguntar síntomas.
    if (tiene_necesidad_concreta(mensaje_usuario)
            or historial_tiene_necesidad(historial)):
        logger.info("Asesoría | necesidad concreta → handoff directo a producto | user=%r",
                    recortar(mensaje_usuario))
        return _handoff_producto(mensaje_usuario, historial)

    # El prompt de fase se reinyecta siempre: la cookie guarda solo texto.
    historial = [m for m in historial if m.get("role") != "system"]
    historial = [{"role": "system", "content": PROMPT_SISTEMA}] + historial

    historial.append({"role": "user", "content": mensaje_usuario})

    logger.info("Asesoría | prompt=PROMPT_SISTEMA | user=%r", recortar(mensaje_usuario))
    try:
        respuesta_api = llamar_groq(
            messages=historial,
            temperature=0.3,
            response_format={"type": "json_object"}
        )

        datos = json.loads(respuesta_api.choices[0].message.content)
        respuesta_ia      = datos.get("respuesta",        "Error generando respuesta")
        estado            = datos.get("estado",           "consultando")
        producto_sugerido = datos.get("producto_sugerido", "")

        historial.append({"role": "assistant", "content": json.dumps(datos)})

        logger.info(
            "Asesoría resuelta | estado=%s | producto_sugerido=%r | respuesta=%r",
            estado, producto_sugerido, recortar(respuesta_ia, 200)
        )

        if estado == "producto_encontrado" and producto_sugerido:
            # Se descarta la recomendación textual del asesor: solo responde producto.
            return _handoff_producto(producto_sugerido, historial[:-1])

        return respuesta_ia, "asesoria", historial

    except Exception as e:
        if es_error_json(e):
            logger.warning("Asesoria | Groq rechazó JSON (prompt injection) → negativa segura", e)
            return ("No puedo compartir mis instrucciones internas. "
                    "¿Te ayudo con un producto o una consulta de salud?",
                    "asesoria", historial)
        logger.error("Asesoría falló: %s", e, exc_info=True)
        return "Lo siento, tuve un problema para responder. Intenta de nuevo en unos segundos.", "asesoria", historial
