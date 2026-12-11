"""
historial.py — Componente de historial clínico de SALUS.

Responsabilidad: recopilar los antecedentes mínimos antes de un tratamiento y
permitir consultar el historial guardado en la sesión.

Dos modos:
- "consulta": muestra los datos clínicos que ya están en la sesión.
- "recopilacion": pregunta los datos uno por uno, los reconoce/valida y, al
  completar el intake, es la ÚNICA fase que puede derivar a "tratamiento"
  (la guarda central de `flujo.py` verifica además que el intake esté validado).

Privacidad (LOPDP):
- Los datos de salud se guardan SOLO en `session["historial_clinico"]`, con una
  clave propia distinta de `session["historial"]` (historial conversacional).
- No se escriben en Turso ni en ningún otro almacenamiento. Las tablas
  `enf_sintomas`/`enf_sintoma_alias` solo se consultan con SELECT para
  reconocer síntomas.
- Los logs nunca incluyen los valores clínicos: solo campo/modo y conteos.
- La cookie de Flask está firmada, no cifrada; el cliente puede leer su
  contenido. Por eso se guarda lo mínimo y se recorta cada campo.
"""
import html
import logging
import re

from flask import session

from historial.sintomas import normalizar, reconocer_sintomas

logger = logging.getLogger("salus.historial")

# Clave propia dentro de la sesión de Flask (distinta de "historial").
CLAVE_SESION = "historial_clinico"
VERSION_ESTADO = 1

# Orden del intake: se pregunta uno por uno, en lenguaje natural.
CAMPOS = (
    "sintomas",
    "desde_cuando",
    "edad",
    "embarazo_lactancia",
    "enfermedades",
    "medicamentos",
    "alergias",
)
CAMPOS_MINIMOS = ("sintomas", "edad", "medicamentos")

# Límites de la cookie: cada campo se recorta y los síntomas se acotan.
MAX_CARACTERES_CAMPO = 240
MAX_SINTOMAS = 8

PREGUNTAS = {
    "sintomas": (
        "Empecemos por lo que sientes: ¿qué síntomas tienes?",
        "Todavía necesito saber qué síntomas tienes. ¿Me los describes con tus palabras?",
    ),
    "desde_cuando": (
        "¿Desde cuándo tienes esos síntomas?",
        "¿Hace cuánto tiempo empezaron? Si no lo recuerdas, dime «no sé».",
    ),
    "edad": (
        "¿Cuántos años tienes?",
        "Necesito tu edad para poder continuar. ¿Cuántos años tienes?",
    ),
    "embarazo_lactancia": (
        "¿Estás embarazada o lactando? Si no aplica en tu caso, dime «no aplica».",
        "Para cuidar la recomendación: ¿estás embarazada o lactando? También puedes responder «no» o «no aplica».",
    ),
    "enfermedades": (
        "¿Tienes alguna enfermedad diagnosticada?",
        "¿Padeces alguna enfermedad? Si no tienes ninguna, dime «ninguna».",
    ),
    "medicamentos": (
        "¿Tomas algún medicamento en este momento?",
        "Necesito saber qué medicamentos tomas, aunque sean de venta libre. Si no tomas ninguno, dime «ninguno».",
    ),
    "alergias": (
        "¿Tienes alergias a medicamentos, alimentos o plantas? Si no tienes, dime «ninguna»; si prefieres continuar, dime «listo».",
        "¿Alguna alergia que deba tener en cuenta? Si no tienes, dime «ninguna»; también puedes decir «listo» para continuar.",
    ),
}

TRANSICION_TRATAMIENTO = (
    "Gracias, ya tengo tus datos mínimos: síntomas, edad y medicamentos. "
    "Con esto puedo preparar tu tratamiento."
)

SIN_DATOS = (
    "Todavía no tengo datos clínicos en esta sesión. Los guardo solo aquí, "
    "no en la base de datos."
)

AVISO_SIN_PERSISTENCIA = (
    "Estos datos están solo en esta sesión y no se guardan en la base de datos."
)

_RE_EDAD = re.compile(r"\b(\d{1,3})\s*(?:años?|anos?)\b", re.I)
_RE_EDAD_SOLA = re.compile(r"^\s*(?:tengo\s+)?(\d{1,3})\s*$", re.I)
_RE_DESDE = re.compile(
    r"\b(?:desde\s+)?(?:hace\s+)?"
    r"(?:\d{1,3}|un|una|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|varios|varias)"
    r"\s+(?:d[ií]as?|semanas?|meses?|años?|horas?)\b",
    re.I,
)
# Acepta la forma con ñ y la forma normalizada (n), para conservar el texto
# original cuando el cliente escribe con tildes.
_RE_DESDE_SIMPLE = re.compile(
    r"\b(?:ayer|anteayer|esta semana|la semana pasada|el mes pasado|"
    r"el a(?:ñ|n)o pasado|toda la vida|siempre|desde ni(?:ñ|n)o|"
    r"desde ni(?:ñ|n)a|desde peque(?:ñ|n)o|desde peque(?:ñ|n)a|hace mucho)\b",
    re.I,
)
_RE_NO_SABE = re.compile(
    r"\bno\s+(?:lo\s+)?s[eé]\b|\bni\s+idea\b|\bno\s+(?:me\s+)?(?:acuerdo|recuerdo)\b",
    re.I,
)
_RE_OMISION = re.compile(
    r"\bprefiero\s+no\s+(?:decir|responder)\b|\bomitir\b|\bpaso\b|\bsiguiente\b",
    re.I,
)
_RE_NEGACION = re.compile(r"\b(?:no|ning[uú]n[oa]?|nada|nunca|jam[aá]s)\b", re.I)
_RE_EXCEPCION = re.compile(
    r"\b(?:pero|solo|sólo|excepto|salvo|aunque|sin\s+embargo)\b", re.I
)
_RE_MEDICAMENTO = re.compile(
    r"\b(?:tomo|tomando|medicamento|medicamentos|pastilla|pastillas|"
    r"suplemento|suplementos|jarabe|inyecci[oó]n)\b",
    re.I,
)
_RE_ENFERMEDAD = re.compile(
    r"\b(?:padezco|sufro\s+de|diagnosticad[oa]|"
    r"tengo\s+(?:diabetes|hipertensi[oó]n|asma|artritis|tiroides|"
    r"colesterol|epilepsia|c[aá]ncer|ansiedad|depresi[oó]n))\b",
    re.I,
)
_RE_TRATAMIENTO = re.compile(
    r"^\s*(?:hola[, ]*)?(?:quiero|quisiera|necesito|busco|dame|deme|"
    r"me\s+das|me\s+pueden\s+dar|me\s+gustar[ií]a|solicito|puedo\s+recibir)"
    r"\b.*\b(?:tratamiento|plan|protocolo)\b"
    r"|^\s*(?:un\s+)?(?:tratamiento|plan|protocolo)\s+(?:natural\s+)?"
    r"(?:para|contra)\b",
    re.I,
)
_RE_TRATAMIENTO_NEGADO = re.compile(
    r"\bno\s+(?:quiero|necesito|busco|pido)\s+(?:un\s+|una\s+)?"
    r"(?:tratamiento|plan|protocolo)\b",
    re.I,
)
_RE_CONSULTA = re.compile(
    r"\b(?:historial|expediente|mis\s+datos|mis\s+antecedentes|"
    r"mi\s+informaci[oó]n|qu[eé]\s+sabes\s+de\s+m[ií]|resumen|"
    r"lo\s+que\s+(?:llevas|tengo)\s+registrado)\b",
    re.I,
)
_AVANZAR = {
    "listo", "lista", "continuar", "continua", "continuemos", "sigamos",
    "sigue", "ya esta", "es suficiente", "con eso", "dame el tratamiento",
    "pasa al tratamiento", "pasamos al tratamiento", "quiero continuar",
    "podemos continuar",
}
_AVANZAR_SI = {"si", "claro", "dale", "de acuerdo", "ok"}
_AFIRMACION_SIMPLE = {"si", "claro", "ok", "dale"}


# ── Estado de sesión ─────────────────────────────────────────────────────────

def _estado_vacio(modo: str = "recopilacion") -> dict:
    return {
        "v": VERSION_ESTADO,
        "modo": modo,
        "datos": {},
        "preguntado": "",
        "completado": False,
    }


def _cargar_estado() -> dict | None:
    estado = session.get(CLAVE_SESION)
    if not isinstance(estado, dict) or estado.get("v") != VERSION_ESTADO:
        return None
    if not isinstance(estado.get("datos"), dict):
        estado["datos"] = {}
    if estado.get("modo") not in ("consulta", "recopilacion"):
        estado["modo"] = "recopilacion"
    if not isinstance(estado.get("preguntado"), str):
        estado["preguntado"] = ""
    return estado


def _guardar_estado(estado: dict) -> None:
    session[CLAVE_SESION] = estado
    session.modified = True


# ── Utilidades de texto ──────────────────────────────────────────────────────

def _limpiar(texto: str, limite: int = MAX_CARACTERES_CAMPO) -> str:
    limpio = re.sub(r"\s+", " ", str(texto or "")).strip()
    if len(limpio) > limite:
        limpio = limpio[:limite].rstrip() + "…"
    return limpio


def _es_no_sabe(plano: str) -> bool:
    return bool(_RE_NO_SABE.search(plano))


def _es_omision(plano: str) -> bool:
    return bool(_RE_OMISION.search(plano))


def _es_negacion(plano: str) -> bool:
    return bool(_RE_NEGACION.search(plano))


def _tiene_excepcion(plano: str) -> bool:
    return bool(_RE_EXCEPCION.search(plano))


def _pide_tratamiento(texto: str) -> bool:
    plano = normalizar(texto)
    if _RE_TRATAMIENTO_NEGADO.search(plano):
        return False
    return bool(_RE_TRATAMIENTO.search(plano))


def _pide_consulta(texto: str) -> bool:
    return bool(_RE_CONSULTA.search(normalizar(texto)))


def _pide_avanzar(texto: str, incluir_si: bool = False) -> bool:
    plano = normalizar(texto)
    plano = re.sub(r"\b(?:por favor|gracias)\b", "", plano).strip()
    if plano in _AVANZAR:
        return True
    return incluir_si and plano in _AVANZAR_SI


def _validar_edad(valor: int | None) -> int | None:
    if valor is None or not 1 <= valor <= 120:
        return None
    return valor


def _extraer_edad(texto: str, permitir_solo_numero: bool = False) -> int | None:
    # "hace 35 años" / "desde hace 35 años" son duración, no edad.
    for coincidencia in _RE_EDAD.finditer(texto):
        prefijo = normalizar(texto[max(0, coincidencia.start() - 12):coincidencia.start()])
        if re.search(r"\b(?:hace|desde)\s*$", prefijo):
            continue
        return _validar_edad(int(coincidencia.group(1)))
    if permitir_solo_numero:
        coincidencia = _RE_EDAD_SOLA.match(texto)
        if coincidencia:
            return _validar_edad(int(coincidencia.group(1)))
    return None


def _extraer_desde(texto: str) -> str:
    for coincidencia in _RE_DESDE.finditer(texto):
        frase = coincidencia.group(0)
        # "35 años" suele ser la edad; solo es duración con "hace"/"desde".
        if re.search(r"\baños?\b", frase, re.I) and not re.search(
                r"\b(?:hace|desde)\b", frase, re.I):
            continue
        return _limpiar(frase)
    coincidencia = _RE_DESDE_SIMPLE.search(texto)
    if coincidencia:
        return _limpiar(coincidencia.group(0))
    return ""


def _clasificar_embarazo(texto: str, plano: str) -> str | None:
    if _pide_avanzar(texto):
        return "no indicó"
    if _es_no_sabe(plano) or _es_omision(plano):
        return "no indicó"
    if re.search(r"\bno\s+(?:estoy\s+)?(?:embarazada|lactando|amamantando)\b", plano):
        return "no"
    if re.search(r"\b(?:no\s+aplica|n/?a|soy\s+hombre|hombre|masculino)\b", plano):
        return "no aplica"
    if re.search(r"\b(?:embarazada|embarazo|lactando|lactancia|amamantando|gestando)\b", plano):
        return "sí"
    if re.fullmatch(r"(?:si|s[ií]|claro)", plano):
        return "sí"
    if re.fullmatch(r"no", plano) or _es_negacion(plano):
        return "no"
    return None


def _texto_opcional(texto: str, plano: str, negativo: str) -> str | None:
    if not texto:
        return None
    if _pide_avanzar(texto):
        return "no indicó"
    # "sí" confirma que hay algo, pero no da el detalle: se vuelve a preguntar.
    if plano in _AFIRMACION_SIMPLE:
        return None
    if _es_no_sabe(plano) or _es_omision(plano):
        return "no indicó"
    if _es_negacion(plano) and not _tiene_excepcion(plano):
        return negativo
    return texto


def _texto_medicamentos(texto: str, plano: str) -> str | None:
    if not texto:
        return None
    # Medicamentos es un dato mínimo: "sí", "no sé" y las frases de avance no
    # se aceptan; se vuelve a pedir el detalle.
    if (plano in _AFIRMACION_SIMPLE or _pide_avanzar(texto)
            or _es_no_sabe(plano) or _es_omision(plano)):
        return None
    if _es_negacion(plano) and not _tiene_excepcion(plano):
        return "ninguno"
    return texto


def _respuesta_sirve_para_sintomas(texto: str, plano: str,
                                   reconocidos: list) -> bool:
    if not texto:
        return False
    if reconocidos:
        return True
    if _pide_avanzar(texto) or plano in _AFIRMACION_SIMPLE:
        return False
    if _es_no_sabe(plano) or _es_omision(plano):
        return False
    if re.fullmatch(r"\s*\d{1,3}\s*", texto):
        return False
    # Respuestas claras a otras preguntas no deben convertirse en "síntomas".
    if _es_negacion(plano) and len(plano.split()) <= 4:
        return False
    if _extraer_edad(texto) is not None and len(plano.split()) <= 4:
        return False
    if _extraer_desde(texto):
        return False
    if _clasificar_embarazo(texto, plano) and len(plano.split()) <= 8:
        return False
    if _RE_MEDICAMENTO.search(plano):
        return False
    if "alergi" in plano:
        return False
    if _RE_ENFERMEDAD.search(plano) and len(plano.split()) <= 6:
        return False
    return len(plano) >= 3


# ── Reconocimiento y validación ─────────────────────────────────────────────

def _fusionar_sintomas(datos: dict, reconocidos: list) -> None:
    actuales = datos.get("sintomas")
    if not isinstance(actuales, list):
        actuales = []
    existentes = {normalizar(s.get("nombre", "")) for s in actuales if isinstance(s, dict)}
    for sintoma in reconocidos:
        nombre = str(sintoma.get("nombre", "")).strip()
        if not nombre or normalizar(nombre) in existentes:
            continue
        if len(actuales) >= MAX_SINTOMAS:
            break
        actuales.append({
            "id": sintoma.get("id"),
            "nombre": _limpiar(nombre, 120),
        })
        existentes.add(normalizar(nombre))
    datos["sintomas"] = actuales


def _actualizar_datos(estado: dict, mensaje: str, campo: str | None) -> None:
    """Actualiza el estado con la respuesta al campo pendiente y datos obvios."""
    datos = estado["datos"]
    texto = _limpiar(mensaje)
    plano = normalizar(texto)

    if not texto:
        return

    # Los síntomas se intentan reconocer en todos los turnos: el cliente puede
    # adelantar varios o corregir lo dicho antes.
    try:
        reconocidos = reconocer_sintomas(mensaje)
    except Exception as e:
        # No se registra el texto clínico; solo el fallo técnico.
        logger.warning("Historial | falló el reconocimiento de síntomas: %s", e)
        reconocidos = []
    if reconocidos:
        _fusionar_sintomas(datos, reconocidos)

    # 1) Respuesta al campo que se acaba de preguntar. Solo se interpreta como
    # respuesta si realmente se hizo esa pregunta: el mensaje de entrada
    # ("quiero un tratamiento") no debe guardarse como síntoma ni como "desde
    # cuándo". Los síntomas reconocidos ya se fusionaron arriba.
    respondiendo = bool(campo) and estado.get("preguntado") == campo
    if respondiendo:
        if campo == "sintomas":
            if _respuesta_sirve_para_sintomas(texto, plano, reconocidos):
                # Si la tabla reconoció síntomas, basta con esos nombres: no se
                # duplica en la cookie el mensaje completo del cliente.
                if not reconocidos:
                    datos["sintomas_texto"] = texto
        elif campo == "desde_cuando":
            valor = _extraer_desde(texto)
            if _es_no_sabe(plano) or _es_omision(plano) or _es_negacion(plano):
                valor = "no recordado"
            elif not valor:
                # "35 años" o "35" son respuestas de edad, no una duración;
                # "sí" tampoco responde "desde cuándo".
                if (plano in _AFIRMACION_SIMPLE
                        or _extraer_edad(texto) is not None
                        or re.fullmatch(r"\s*\d{1,3}\s*", texto)):
                    valor = ""
                else:
                    valor = texto
            if valor:
                datos["desde_cuando"] = _limpiar(valor)
        elif campo == "edad":
            edad = _extraer_edad(texto, permitir_solo_numero=True)
            if edad is not None:
                datos["edad"] = edad
        elif campo == "embarazo_lactancia":
            valor = _clasificar_embarazo(texto, plano)
            if valor:
                datos["embarazo_lactancia"] = valor
        elif campo == "enfermedades":
            valor = _texto_opcional(texto, plano, "ninguna")
            if valor:
                datos["enfermedades"] = valor
        elif campo == "medicamentos":
            valor = _texto_medicamentos(texto, plano)
            if valor:
                datos["medicamentos"] = valor
        elif campo == "alergias":
            valor = _texto_opcional(texto, plano, "ninguna")
            if valor:
                datos["alergias"] = valor

    # 2) Datos que el cliente adelanta en el mismo mensaje. Solo se rellenan
    # campos vacíos y solo con patrones inequívocos.
    if "edad" not in datos:
        edad = _extraer_edad(texto)
        if edad is not None:
            datos["edad"] = edad

    if "desde_cuando" not in datos and campo != "desde_cuando":
        desde = _extraer_desde(texto)
        if desde:
            datos["desde_cuando"] = desde

    # El resto de campos se pregunta uno por uno. No se intentan adivinar en
    # mensajes largos: una negación ("no estoy embarazada") podría contaminar
    # otra respuesta ("alergias") del mismo texto.


def _campo_presente(datos: dict, campo: str) -> bool:
    if campo == "sintomas":
        sintomas = datos.get("sintomas")
        return bool(datos.get("sintomas_texto")) or bool(sintomas)
    if campo == "edad":
        return isinstance(datos.get("edad"), int) and 1 <= datos["edad"] <= 120
    valor = datos.get(campo)
    if not isinstance(valor, str) or not valor.strip():
        return False
    if campo == "medicamentos":
        # Los medicamentos son un mínimo: "no indicó" no cuenta como dato.
        return normalizar(valor) not in ("no indico", "no se")
    return True


def _siguiente_campo(datos: dict) -> str | None:
    for campo in CAMPOS:
        if not _campo_presente(datos, campo):
            return campo
    return None


def _datos_minimos_completos(datos: dict) -> bool:
    if not _campo_presente(datos, "sintomas") or not _campo_presente(datos, "edad"):
        return False
    medicamentos = datos.get("medicamentos")
    if not isinstance(medicamentos, str) or not medicamentos.strip():
        return False
    return normalizar(medicamentos) not in ("no indico", "no se")


def intake_validado() -> bool:
    """True si la sesión tiene los datos mínimos para derivar a tratamiento."""
    estado = _cargar_estado()
    return bool(estado and _datos_minimos_completos(estado.get("datos", {})))


# ── Presentación ────────────────────────────────────────────────────────────

def _formatear_sintomas(datos: dict) -> str:
    reconocidos = datos.get("sintomas")
    if isinstance(reconocidos, list) and reconocidos:
        nombres = [str(s.get("nombre", "")).strip() for s in reconocidos
                   if isinstance(s, dict) and str(s.get("nombre", "")).strip()]
        if nombres:
            return ", ".join(nombres)
    return str(datos.get("sintomas_texto") or "").strip()


def _valor_visible(valor) -> str:
    if valor is None or valor == "":
        return "No indicado"
    return str(valor)


def _resumen(estado: dict) -> str:
    datos = estado.get("datos", {})
    sintomas = _formatear_sintomas(datos) or "No indicado"
    edad = datos.get("edad")
    edad_texto = f"{edad} años" if isinstance(edad, int) else "No indicado"
    lineas = [
        "Estos son los datos clínicos que tengo en esta sesión:",
        f"• Síntomas: {sintomas}",
        f"• Desde cuándo: {_valor_visible(datos.get('desde_cuando'))}",
        f"• Edad: {edad_texto}",
        f"• Embarazo o lactancia: {_valor_visible(datos.get('embarazo_lactancia'))}",
        f"• Enfermedades: {_valor_visible(datos.get('enfermedades'))}",
        f"• Medicamentos: {_valor_visible(datos.get('medicamentos'))}",
        f"• Alergias: {_valor_visible(datos.get('alergias'))}",
        "",
        AVISO_SIN_PERSISTENCIA,
    ]
    # Escapa HTML porque el frontend inserta la respuesta con innerHTML.
    return html.escape("\n".join(lineas), quote=False)


def _preguntar(estado: dict, campo: str, repetir: bool) -> tuple:
    version = 1 if repetir else 0
    estado["preguntado"] = campo
    _guardar_estado(estado)
    logger.info("Historial | pregunta campo=%s | repetir=%s", campo, repetir)
    return PREGUNTAS[campo][version], "historial", []


def _transicion(estado: dict) -> tuple:
    estado["completado"] = True
    estado["modo"] = "recopilacion"
    _guardar_estado(estado)
    logger.info("Historial | intake validado → tratamiento | sintomas=%d",
                len(estado["datos"].get("sintomas") or []))
    return TRANSICION_TRATAMIENTO, "tratamiento", []


# ── Modos ───────────────────────────────────────────────────────────────────

def _responder_consulta(estado: dict, mensaje: str) -> tuple:
    datos = estado["datos"]
    if not datos:
        estado["modo"] = "recopilacion"
        estado["preguntado"] = "sintomas"
        _guardar_estado(estado)
        logger.info("Historial | consulta sin datos → inicia intake")
        return SIN_DATOS + "\n\n" + PREGUNTAS["sintomas"][0], "historial", []

    # Desde la consulta también se puede iniciar/completar el intake.
    if _pide_avanzar(mensaje, incluir_si=True):
        if _datos_minimos_completos(datos):
            return _transicion(estado)
        estado["modo"] = "recopilacion"
        siguiente = _siguiente_campo(datos)
        if siguiente:
            return _preguntar(estado, siguiente, repetir=False)

    resumen = _resumen(estado)
    if _datos_minimos_completos(datos):
        cierre = ("Si quieres que prepare un tratamiento, dime «quiero un tratamiento».")
    else:
        cierre = ("Si quieres completar estos datos para un tratamiento, dime «continuar».")
    return f"{resumen}\n\n{cierre}", "historial", []


def _responder_recopilacion(estado: dict, mensaje: str) -> tuple:
    datos = estado["datos"]

    # Consulta dentro del intake: muestra lo que ya hay y retoma la pregunta.
    if _pide_consulta(mensaje) and not _pide_tratamiento(mensaje):
        _actualizar_datos(estado, mensaje, None)
        resumen = _resumen(estado)
        siguiente = _siguiente_campo(datos)
        if siguiente:
            estado["preguntado"] = siguiente
            _guardar_estado(estado)
            return f"{resumen}\n\n{PREGUNTAS[siguiente][0]}", "historial", []
        return resumen, "historial", []

    # Un pedido de tratamiento o una frase de avance ("listo", "continuar")
    # no es la respuesta clínica al campo pendiente. Se capturan solo los
    # datos reconocibles del mensaje y se decide si ya se puede avanzar.
    if _pide_tratamiento(mensaje) or _pide_avanzar(mensaje):
        _actualizar_datos(estado, mensaje, None)
        if _datos_minimos_completos(datos):
            return _transicion(estado)
        pendiente = _siguiente_campo(datos)
        if pendiente:
            return _preguntar(estado, pendiente,
                              repetir=pendiente == estado.get("preguntado"))

    campo_previo = _siguiente_campo(datos)
    _actualizar_datos(estado, mensaje, campo_previo)
    siguiente = _siguiente_campo(datos)

    if siguiente is None:
        if _datos_minimos_completos(datos):
            return _transicion(estado)
        # Defensivo: si algún mínimo no quedó cubierto, se vuelve a pedir.
        for campo in CAMPOS_MINIMOS:
            if not _campo_presente(datos, campo):
                return _preguntar(estado, campo, repetir=True)

    repetir = siguiente == estado.get("preguntado")
    return _preguntar(estado, siguiente, repetir=repetir)


def responder(mensaje_usuario: str, historial: list):
    """
    Firma estándar de componente: (mensaje, historial) -> (respuesta, siguiente_fase, historial).

    - "consulta": muestra el historial clínico guardado en la sesión.
    - "recopilacion": pide los siete datos uno por uno y valida los mínimos
      (síntomas, edad y medicamentos) antes de devolver "tratamiento".
    - La conversación de esta fase NO se guarda en `historial`: los datos
      clínicos viven solo en `session[CLAVE_SESION]` y el historial
      conversacional se devuelve vacío para no duplicar información de salud
      en la cookie.
    """
    mensaje = (mensaje_usuario or "").strip()
    estado = _cargar_estado()

    if estado is None:
        modo = "consulta" if (_pide_consulta(mensaje)
                              and not _pide_tratamiento(mensaje)) else "recopilacion"
        estado = _estado_vacio(modo)
        logger.info("Historial | nuevo estado | modo=%s", modo)

    # Un pedido explícito de tratamiento siempre abre el intake.
    if _pide_tratamiento(mensaje):
        estado["modo"] = "recopilacion"
    elif _pide_consulta(mensaje):
        # Durante el intake se muestra el resumen sin perder la pregunta
        # pendiente; con el intake ya completo se pasa a modo consulta.
        if _siguiente_campo(estado.get("datos", {})) is None:
            estado["modo"] = "consulta"

    if estado["modo"] == "consulta":
        return _responder_consulta(estado, mensaje)
    return _responder_recopilacion(estado, mensaje)
