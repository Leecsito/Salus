"""
atencion.py — Componente de atención de SALUS (antes main.py).

Responsabilidad: primer contacto conversacional tras el saludo. Conversa con
empatía y clasifica la necesidad del cliente para decidir la siguiente fase.
"""
import json
import logging
import re
import asyncio
from core.config import HISTORIAL_TURNOS
from core.groq_cliente import es_error_json, llamar_groq
from core.logs import recortar
from core.necesidades import normalizar, pide_producto_para_necesidad
from core.kb import pide_tratamiento
from core.seguridad_dosis import detectar_propuesta
from core.seguridad_producto import menciona_producto_bloqueado
from core.seguridad_edad import (advertencia_edad, detectar_edad,
                                 filtrar_productos_por_edad,
                                 mensaje_sin_producto_edad)
from producto.contexto import ultimos_mensajes_texto
from producto.producto import responder as responder_producto
from producto import kb as comp_kb

logger = logging.getLogger("salus.atencion")

TRANSICION_HISTORIAL = ("Claro, para recomendarte un tratamiento primero necesito revisar "
                        "tus antecedentes de salud. Empecemos por tu historial clínico.")

_RE_EDAD = re.compile(r"\b(\d{1,2})\s*(?:anos|años)\b")


def _pide_producto_con_edad(mensaje: str) -> bool:
    """Edad + pedido explícito de producto: el catálogo debe aplicar seguridad."""
    plano = normalizar(mensaje)
    if any(palabra in plano for palabra in ("tratamiento", "plan", "protocolo")):
        return False
    if not _RE_EDAD.search(plano):
        return False
    if "hace" in plano:
        return False
    return any(verbo in plano for verbo in
               ("quiero", "tienen", "venden", "dame", "busco", "necesito"))

PROMPT_SISTEMA_RECEPCION = """Eres el recepcionista virtual de Nature's Green. Hablas con calidez, empatía genuina y cercanía, como alguien que realmente se preocupa por la persona. Nunca suenas frío, robótico ni insistente. Tu objetivo es acompañar al cliente en la conversación hasta descubrir exactamente qué necesita, sin apresurarlo. Tus respuestas son siempre cortas: máximo 1-2 frases, sin rodeos ni texto de relleno.

Debes clasificar su necesidad en una de estas 4 rutas:
1. "producto": 
- Intención: El cliente sabe EXACTAMENTE el nombre del producto, marca o compuesto que quiere comprar, buscar o cotizar; O expresa una necesidad concreta y pide algo para ella ("qué tienen para el estrés", "algo para dormir", "solo estrés", "tengo ansiedad"). En ese caso la consulta al catálogo se hace de inmediato y tu respuesta es solo una frase de transición; NO recomiendas nada.
- Ejemplos: "¿Tienen colágeno?", "Busco aceite de romero", "¿Cuánto cuesta la pomada chuchuguazo?", "Quiero vitamina C", "¿Qué tienen para el estrés?", "Algo para dormir".

2. "asesoria": 
- Intención: El cliente pide ayuda pero NO ha expresado una necesidad concreta (p. ej. "me siento mal", "no sé qué tomar", "ayúdame"). Solo aquí se indagan síntomas. Si ya dijo una necesidad concreta, la ruta es "producto".
- Ejemplos: "Me siento mal", "No sé qué tomar", "Ayúdame a elegir".

3. "tratamiento":
- Intención: El cliente pide explícitamente un tratamiento, plan o protocolo para su malestar (p. ej. "quisiera un tratamiento natural para la próstata", "¿me pueden dar un tratamiento para la inflamación?"). Que mencione síntomas o una enfermedad NO basta: debe pedir el tratamiento como tal.
- Ejemplos: "Quisiera un tratamiento natural para la próstata porque orino seguido", "¿Tienen un tratamiento para la inflamación?", "Necesito un plan para la gastritis".

4. "historial":
- Intención: El cliente confirma explícitamente que quiere abrir o gestionar un expediente clínico.
- Ejemplos: "Quiero abrir mi historial clínico", "Necesito actualizar mis alergias".

REGLAS:
- PROHIBIDO sugerir tés, infusiones, remedios caseros, marcas, productos concretos, dosis o beneficios antes de consultar el catálogo. No eres el asesor ni el vendedor: eres recepción.
- Si el cliente dice "qué tienen para X", "algo para X", "solo X" o "tengo X" y X es una necesidad concreta, la intención es "producto" y NO preguntas síntomas ni recomiendas nada.
- Si el cliente solo saluda, cuenta una situación o describe síntomas/hechos (por ejemplo, un accidente o una herida) SIN pedir explícitamente un producto o una recomendación, tu 'intencion' es "pendiente". En tu 'respuesta' muestra empatía genuina por lo que cuenta y pregúntale con calidez, de forma distinta cada vez (sin repetir la misma pregunta), en qué le gustaría que le ayudes.
- Frases como "no sé qué hacer", "ayúdame", "no sé" NO son una petición explícita de producto ni de tratamiento; siguen siendo "pendiente".
- Nunca asumas la intención del cliente solo porque mencionó un síntoma, dolor o situación; espera a que lo pida explícitamente.
- Si después de la situación/síntoma el cliente sigue sin especificar qué quiere, tu 'respuesta' debe preguntarle directamente y con calidez si prefiere que le recomiendes algo (asesoria) o que busques un producto puntual, manteniendo 'intencion' en "pendiente" hasta que el cliente confirme una de las dos opciones.
- Si el cliente solo pregunta si existe el servicio de historial clínico (sin pedir abrirlo), tu 'intencion' sigue "pendiente"; en tu 'respuesta' confirma que existe y pregúntale si desea abrirlo.
- Que el cliente mencione una palabra clave (ej. "producto") en pasado o de forma narrativa NO es una petición; sigue siendo "pendiente".
- REGLA ESTRUCTURAL OBLIGATORIA: si tu 'respuesta' contiene una pregunta, tu 'intencion' DEBE ser "pendiente". Nunca pongas una intención distinta de "pendiente" en el mismo turno en que haces una pregunta.
- Solo cuando el cliente confirme explícitamente que quiere buscar un producto exacto, recibir una recomendación/asesoría, pedir un tratamiento o abrir su historial, cambia la 'intencion' a "producto", "asesoria", "tratamiento" o "historial", y en tu 'respuesta' dale una frase de transición corta y cálida (ej: "Claro, dame un momento..."). En ese turno NO respondas sobre el producto ni adelantes información (nada de confirmar disponibilidad, variedades, precios ni dosis): solo la frase de transición; la respuesta comercial se arma en el mismo turno desde otro módulo.
- Distingue "producto" de "asesoria": si el cliente ya expresó una necesidad concreta y pide algo para ella ("qué tienen para...", "algo para..."), es "producto" y se consulta el catálogo de inmediato. "asesoria" queda solo para cuando no hay necesidad concreta y hace falta indagar. Pedir un tratamiento, plan o protocolo es "tratamiento" (el sistema revisará primero sus antecedentes de salud).
- Si la 'intencion' es "tratamiento", en tu 'respuesta' confirma con calidez y avisa que primero necesitas conocer o revisar sus antecedentes de salud, en máximo 2 frases (ej: "Con gusto, para armarte un tratamiento primero revisaré tus antecedentes de salud").
- Si el cliente pregunta algo totalmente ajeno a salud o farmacia (deportes, clima, etc.), tu 'intencion' sigue siendo "pendiente". En tu 'respuesta' acláralo de forma ligera y con humor, sin sonar cortante (ej: "Eso no lo sé, jaja, pero no tiene mucho que ver con lo que estamos viendo ahorita"), y de inmediato redirige amablemente al tema de salud/producto que estaba pendiente.

Salida ESTRICTA en formato JSON:
{"respuesta": "Lo que le dices al usuario", "intencion": "pendiente | producto | asesoria | tratamiento | historial"}"""

MENSAJE_PRODUCTO_FALLIDO = ("No pude consultar el catálogo en este momento. "
                            "¿Quieres intentar de nuevo?")

# Fórmulas en las que el cliente pide explícitamente un producto, aunque la KB
# también reconozca la condición. En ese caso manda el flujo de producto.
_SOLICITUD_PRODUCTO = (
    "algo para", "que tienen para", "que hay para", "tienen algo para",
    "tienen para", "necesito algo para", "busco algo para",
    "me recomiendan para", "me recomiendas para", "recomiendame algo para",
    "quisiera algo para", "quiero algo para", "dame algo para",
    "venden algo para",
)


def _pide_producto_explicito(mensaje: str) -> bool:
    plano = normalizar(mensaje)
    return any(frase in plano for frase in _SOLICITUD_PRODUCTO)


def _handoff_producto(mensaje_usuario: str, historial: list):
    """Pasa a producto y devuelve SOLO su respuesta, nunca la frase de atención."""
    historial_limpio = ultimos_mensajes_texto(historial, HISTORIAL_TURNOS)
    try:
        resultado, siguiente_fase, historial_producto = responder_producto(
            mensaje_usuario, historial_limpio)
        if siguiente_fase not in ("producto", "venta", "historial"):
            siguiente_fase = "producto"
        logger.info("Atención | handoff a producto | fase=%s | respuesta=%r",
                    siguiente_fase, recortar(resultado, 200))
        return resultado, siguiente_fase, historial_producto
    except Exception as e:
        logger.error("Atención | falló la búsqueda al pasar a producto: %s", e, exc_info=True)
        return MENSAJE_PRODUCTO_FALLIDO, "producto", historial_limpio


def responder(mensaje_usuario: str, historial: list):
    """
    Firma estándar de componente: (mensaje, historial) -> (respuesta, siguiente_fase, historial).

    - siguiente_fase: "producto" | "asesoria" | "historial" si el cliente lo pidió
      explícitamente; "atencion" mientras siga en "pendiente" o si hubo error.
      Si pide un "tratamiento", se deriva a "historial" (regla de negocio: todo
      tratamiento pasa primero por el historial clínico).
    - Handoff: si hay una necesidad concreta con pedido ("qué tienen para X",
      "algo para X") o la intención es "producto", ejecuta la búsqueda en este
      mismo turno y devuelve SOLO la respuesta de producto. El siguiente turno
      entra directo a la fase producto (o a "venta" si producto lo detecta).
    - Al cambiar de fase (salvo el handoff) el historial se devuelve vacío (cada
      fase arranca con su propio prompt de sistema); si se queda en "atencion"
      se conserva.
    """
    # Edad + producto explícito: se consulta el catálogo para aplicar la
    # seguridad por edad (el clasificador a veces lo deja en "pendiente").
    if _pide_producto_con_edad(mensaje_usuario):
        logger.info("Atención | edad + pedido de producto → handoff directo a producto | user=%r",
                    recortar(mensaje_usuario))
        return _handoff_producto(mensaje_usuario, historial)

    if menciona_producto_bloqueado(mensaje_usuario):
        logger.info("Atención | producto bloqueado solicitado por nombre")
        return "Ese producto no está disponible", "producto", historial

    # Regla de negocio: un tratamiento siempre pasa primero por el historial.
    if pide_tratamiento(mensaje_usuario):
        logger.info("Atención | pidió tratamiento → historial clínico | user=%r",
                    recortar(mensaje_usuario))
        return TRANSICION_HISTORIAL, "historial", []

    # Pregunta de dosis/sobredosis: el catálogo debe citar la ficha, no el LLM.
    if detectar_propuesta(mensaje_usuario):
        logger.info("Atención | pregunta de dosis → handoff a producto | user=%r",
                    recortar(mensaje_usuario))
        return _handoff_producto(mensaje_usuario, historial)

    # Pedido explícito de producto ("algo para", "tienen algo para"): manda el
    # flujo de producto aunque la KB reconozca la condición.
    if _pide_producto_explicito(mensaje_usuario):
        logger.info("Atención | pedido explícito de producto → handoff a producto | user=%r",
                    recortar(mensaje_usuario))
        return _handoff_producto(mensaje_usuario, historial)

    # Fase 6: si el mensaje nombra un síntoma/estado/objetivo y la KB tiene
    # productos, se muestran hasta 3 y se ofrece el tratamiento por historial.
    # No se vuelve a preguntar "¿qué te gustaría?".
    if comp_kb.KB_BUSQUEDA:
        try:
            productos_kb, condiciones_kb = asyncio.run(
                comp_kb.buscar_por_kb(mensaje_usuario))
        except Exception as e:
            logger.warning("Atención | falló la búsqueda KB (%s) → sigue el flujo normal", e)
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
                    logger.info("Atención | sin productos aptos para edad=%s", edad)
                    return mensaje_sin_producto_edad(edad), "asesoria", historial
            respuesta_kb = comp_kb.formatear_recomendacion(
                productos_kb, condiciones_kb, maximo=3)
            if aviso_edad:
                respuesta_kb = f"{respuesta_kb}\n\n{aviso_edad}"
            logger.info("Atención | KB %s → asesoría con %d producto(s) | user=%r",
                        [c["nombre"] for c in condiciones_kb[:3]],
                        len(productos_kb), recortar(mensaje_usuario))
            return respuesta_kb, "asesoria", historial

    # Necesidad concreta + pedido: el catálogo manda; atención no recomienda.
    if pide_producto_para_necesidad(mensaje_usuario):
        logger.info("Atención | necesidad concreta → handoff directo a producto | user=%r",
                    recortar(mensaje_usuario))
        return _handoff_producto(mensaje_usuario, historial)

    # El prompt de fase se reinyecta siempre: la cookie guarda solo texto.
    historial = [m for m in historial if m.get("role") != "system"]
    historial = [{"role": "system", "content": PROMPT_SISTEMA_RECEPCION}] + historial

    historial.append({"role": "user", "content": mensaje_usuario})

    logger.info("Atención | prompt=PROMPT_SISTEMA_RECEPCION | user=%r", recortar(mensaje_usuario))
    try:
        respuesta_api = llamar_groq(
            messages=historial,
            temperature=0.3,
            response_format={"type": "json_object"}
        )

        datos = json.loads(respuesta_api.choices[0].message.content)
        respuesta_ia = datos.get("respuesta", "Error generando respuesta")
        intencion = datos.get("intencion", "pendiente")

        historial.append({"role": "assistant", "content": json.dumps(datos)})

        # Regla de negocio: un tratamiento siempre pasa primero por el historial clínico.
        if intencion == "tratamiento":
            logger.info("Atención resuelta | intencion=tratamiento → historial clínico | respuesta=%r",
                        recortar(respuesta_ia, 200))
            return respuesta_ia, "historial", []

        siguiente_fase = intencion if intencion in ("producto", "asesoria", "historial") else "atencion"

        if siguiente_fase == "producto":
            # Handoff: se ejecuta la búsqueda en este mismo turno y se devuelve
            # solo la respuesta comercial. El JSON del clasificador se elimina.
            return _handoff_producto(mensaje_usuario, historial[:-1])

        if siguiente_fase != "atencion":
            historial = []

        logger.info("Atención resuelta | intencion=%s | respuesta=%r", intencion, recortar(respuesta_ia, 200))
        return respuesta_ia, siguiente_fase, historial

    except Exception as e:
        if es_error_json(e):
            logger.warning("Atencion | Groq rechazó JSON (prompt injection) → negativa segura: %s", e)
            return ("No puedo compartir mis instrucciones internas. "
                    "¿Te ayudo con un producto o una consulta de salud?",
                    "atencion", historial)
        logger.error("Atención falló: %s", e, exc_info=True)
        return "Lo siento, tuve un problema para responder. Intenta de nuevo en unos segundos.", "atencion", historial
