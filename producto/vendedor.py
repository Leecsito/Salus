"""
vendedor.py — Generación de la respuesta de ventas con IA.

Responsabilidad: tomar el mensaje del cliente, el término buscado, la
necesidad mencionada y los resultados reales de Turso (y, si la DB no
alcanza, fragmentos web de respaldo), y generar una respuesta
conversacional, breve y natural (sin formato de ficha).
"""
import json
import logging
import re
import unicodedata
from core.groq_cliente import llamar_groq
from core.logs import recortar
from core.precios import corregir_precios
from tratamiento.seguridad import evaluar_producto

logger = logging.getLogger("salus.vendedor")

# Campos que se envían al LLM: solo los útiles para conversar. Los campos
# médicos viajan SOLO cuando el cliente pide un dato puntual (requiere_web):
# así el chat no da dosis por iniciativa propia y el flujo normal conserva
# espacio para más opciones en el prompt.
CAMPOS_VENDEDOR = ("nombre", "marca", "descripcion", "para_que_sirve", "precio", "enlace", "disponible")
CAMPOS_MEDICOS = ("como_tomar", "dosis", "via_administracion",
                  "edad_recomendada", "contraindicaciones", "advertencias")

# Los campos largos se recortan antes de enviarse al LLM (ahorro de tokens);
# el "…" final indica que el dato viene truncado.
MAX_CARACTERES_CAMPO = 200
_CAMPOS_RECORTABLES = ("descripcion", "para_que_sirve")

def _recortar_campo(valor):
    if isinstance(valor, str) and len(valor) > MAX_CARACTERES_CAMPO:
        return valor[:MAX_CARACTERES_CAMPO].rstrip() + "…"
    return valor

# Regla de negocio: solo se comparten enlaces de la tienda. Cualquier otra URL
# (marca, competencia, otras tiendas) se elimina de la respuesta antes de
# mostrarla, aunque el LLM la haya escrito. Si una oración solo contiene URLs
# externas, se descarta completa (evita dejar la mención o el precio ajeno).
_URL_REGEX = re.compile(r"https?://[^\s]+")
_DOMINIO_PERMITIDO = "naturesgreenec.com"

def _filtrar_enlaces(texto: str) -> tuple[str, int]:
    """Elimina URLs que no sean de naturesgreenec.com. Devuelve (texto, n)."""
    eliminados = 0
    conservadas = []
    for oracion in re.split(r"(?<=[.!?])\s+", texto):
        urls = _URL_REGEX.findall(oracion)
        externas = [u for u in urls if _DOMINIO_PERMITIDO not in u.lower()]
        if not externas:
            conservadas.append(oracion)
            continue
        eliminados += len(externas)
        if any(_DOMINIO_PERMITIDO in u.lower() for u in urls):
            # Oración mixta: se quitan solo las URLs externas.
            conservadas.append(_URL_REGEX.sub(
                lambda m: "" if m.group(0) in externas else m.group(0), oracion))
        # Oración con solo URLs externas: se descarta completa.
    limpio = " ".join(conservadas)
    limpio = re.sub(r"[ \t]{2,}", " ", limpio)
    return limpio.strip(), eliminados

# Fichas de marketing genéricas: no sirven para afirmar un beneficio concreto.
_FRASES_GENERICAS = ("calma y el equilibrio", "calma y equilibrio", "bienestar general")
# Frases que prometen acciones que el chat no puede ejecutar.
_PALABRAS_PROMESA = ("carrito", "reservar", "enviar", "agregar al", "añadir al")

def _normalizar_texto(texto: str) -> str:
    """Minúsculas, sin tildes y con espacios simples para comparar fichas."""
    plano = "".join(c for c in unicodedata.normalize("NFKD", (texto or "").lower())
                    if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", plano.replace("\u202f", " ").replace("\xa0", " ")).strip()


_RE_EDAD = re.compile(r"\b(\d{1,2})\s*(?:anos|años)\b")
_RE_MEDICAMENTO = re.compile(
    r"\b(?:tomo|tomando|medicamento|medicamentos|pastillas|farmaco|"
    r"tratamiento farmacologico)\b")
_RE_DOSIS_EXCESIVA = re.compile(
    r"\b(?:sobredosis|mas de la dosis|doble dosis|me haga mas efecto|mas efecto)\b"
    r"|\b(?:puedo|debo|me tomo|tomar)\b[^.]{0,90}\b\d{1,3}\s*(?:al|por)\s*dia\b")


def _edad_mencionada(mensaje: str) -> int | None:
    plano = _normalizar_texto(mensaje)
    for coincidencia in _RE_EDAD.finditer(plano):
        antes = plano[max(0, coincidencia.start() - 15):coincidencia.start()]
        if "hace" in antes:  # duración, no edad
            continue
        edad = int(coincidencia.group(1))
        if 1 <= edad <= 120:
            return edad
    return None


def _menciona_medicamento(mensaje: str) -> bool:
    return bool(_RE_MEDICAMENTO.search(_normalizar_texto(mensaje)))


def _pide_mas_dosis(mensaje: str) -> bool:
    return bool(_RE_DOSIS_EXCESIVA.search(_normalizar_texto(mensaje)))


def requiere_campos_medicos(mensaje: str) -> bool:
    """True si el mensaje exige edad/dosis/medicamentos aunque no pida ficha."""
    return (_edad_mencionada(mensaje) is not None
            or _menciona_medicamento(mensaje)
            or _pide_mas_dosis(mensaje))


def _completar_seguridad(texto: str, mensaje: str, resultados_db: list,
                         termino: str) -> str:
    """
    Refuerzo determinista de seguridad: si el cliente menciona edad, medicamento
    o una dosis excesiva, la respuesta debe citar la edad recomendada, la dosis
    literal o las contraindicaciones/advertencias relacionadas de la ficha.
    """
    producto = _producto_para_dato(resultados_db, termino)
    if not producto:
        return texto
    texto_n = _normalizar_texto(texto)
    extras = []
    edad = _edad_mencionada(mensaje)
    if edad is not None:
        evaluacion = evaluar_producto(producto, {"edad": edad})
        if evaluacion.get("motivos"):
            edad_rec = str(producto.get("edad_recomendada") or "")
            if edad_rec and _normalizar_texto(edad_rec)[:30] not in texto_n:
                extras.append(f"Edad recomendada: {edad_rec}.")
            extras.append("No se recomienda para esa edad.")
    if _menciona_medicamento(mensaje):
        evaluacion = evaluar_producto(producto, {"medicamentos": mensaje})
        if evaluacion.get("motivos") or evaluacion.get("advertencias"):
            for campo in ("contraindicaciones", "advertencias"):
                valor = str(producto.get(campo) or "").strip()
                if valor and _normalizar_texto(valor)[:30] not in texto_n:
                    extras.append(valor)
            extras.append("Consulta con tu médico antes de combinarlo con medicamentos.")
    if _pide_mas_dosis(mensaje):
        dato = str(producto.get("dosis") or producto.get("como_tomar") or "").strip()
        if dato and _normalizar_texto(dato)[:30] not in texto_n:
            extras.append(dato)
        extras.append("No se debe exceder la dosis indicada en la ficha.")
    if not extras:
        return texto
    return f"{texto.rstrip()} {' '.join(dict.fromkeys(extras))}".strip()


def _es_pregunta_dato(mensaje: str) -> bool:
    """True si el cliente pide un dato puntual de la ficha."""
    plano = _normalizar_texto(mensaje)
    return any(p in plano for p in (
        "como se toma", "como tomarlo", "modo de uso", "dosis", "precio",
        "cuanto cuesta", "cuanto vale", "contraindicaciones", "a que hora",
        "cuantas al dia", "cuantas tomas", "antes de", "cuantas capsulas",
        "cuantas pastillas", "cuantas tabletas", "sobredosis", "mas efecto",
    ))


def _campo_dato(mensaje: str, producto: dict | None) -> str:
    """Campo literal que responde la pregunta de dato, si existe en la ficha."""
    if not producto:
        return ""
    plano = _normalizar_texto(mensaje)
    if any(p in plano for p in ("precio", "cuanto cuesta", "cuanto vale")):
        return str(producto.get("precio") or "")
    if "contraindicaciones" in plano:
        return str(producto.get("contraindicaciones") or producto.get("advertencias") or "")
    if any(p in plano for p in ("dosis", "cuantas al dia", "cuantas tomas",
                                "cuantas capsulas", "cuantas pastillas",
                                "cuantas tabletas", "sobredosis", "mas efecto")):
        return str(producto.get("dosis") or producto.get("como_tomar") or "")
    return str(producto.get("como_tomar") or producto.get("dosis")
               or producto.get("via_administracion") or "")


def _producto_para_dato(resultados_db: list, termino: str) -> dict | None:
    """Producto exacto del término o el primero de la lista."""
    objetivo = _normalizar_texto(termino)
    for producto in resultados_db:
        if _normalizar_texto(producto.get("nombre") or "") == objetivo:
            return producto
    return resultados_db[0] if resultados_db else None


def _asegurar_stock(texto: str, resultados_db: list) -> str:
    """Tope duro: si todas las opciones están agotadas, no cerrar sin avisarlo."""
    if not resultados_db or any(p.get("disponible") for p in resultados_db):
        return texto
    plano = _normalizar_texto(texto)
    if any(frase in plano for frase in (
            "no esta disponible", "no está disponible", "agotado", "sin stock",
            "no hay stock", "no disponible")):
        return texto
    return f"{texto.rstrip()} No está disponible en este momento."


def _completar_dato(texto: str, mensaje: str, resultados_db: list,
                    termino: str) -> str:
    """
    Tope duro de datos médicos: si la respuesta no contiene el dato literal
    pedido, lo añade al final. No reemplaza ni acorta lo que dijo el LLM.
    """
    if not _es_pregunta_dato(mensaje):
        return texto
    producto = _producto_para_dato(resultados_db, termino)
    dato = _campo_dato(mensaje, producto)
    if not dato:
        return texto
    dato_n = _normalizar_texto(dato)
    fragmento = " ".join(dato_n.split()[:8])
    if fragmento and fragmento not in _normalizar_texto(texto):
        return f"{texto.rstrip()} {dato}".strip()
    return texto


def _productos_mencionados(texto: str, resultados_db: list) -> list:
    """Nombres del catálogo mencionados en la respuesta (nombre, 3 palabras o slug)."""
    texto_n = _normalizar_texto(texto)
    encontrados = []
    for producto in resultados_db:
        nombre = _normalizar_texto(producto.get("nombre") or "")
        if not nombre:
            continue
        claves = [nombre]
        partes = nombre.split()
        if len(partes) >= 3:
            claves.append(" ".join(partes[:3]))
        enlace = producto.get("enlace") or ""
        if enlace:
            slug = _normalizar_texto(enlace.rstrip("/").split("/")[-1].split("?")[0])
            if slug:
                claves.append(slug)
        if any(clave and clave in texto_n for clave in claves):
            if producto["nombre"] not in encontrados:
                encontrados.append(producto["nombre"])
    return encontrados

def _es_ficha_generica(producto: dict, necesidad: str = "") -> bool:
    """True si la ficha solo trae marketing genérico o 'estrés oxidativo' para estrés emocional."""
    texto = _normalizar_texto(f"{producto.get('descripcion') or ''} {producto.get('para_que_sirve') or ''}")
    if any(frase in texto for frase in _FRASES_GENERICAS):
        return True
    if "estres" in _normalizar_texto(necesidad) and "estres oxidativo" in texto:
        return True
    return False

def _ficha_respalda_necesidad(producto: dict, necesidad: str) -> bool:
    """True si la necesidad aparece literalmente en la ficha del producto."""
    necesidad_n = _normalizar_texto(necesidad)
    if not necesidad_n:
        return True
    ficha = _normalizar_texto(f"{producto.get('descripcion') or ''} {producto.get('para_que_sirve') or ''}")
    return necesidad_n in ficha

def _respuesta_solo_datos(resultados_db: list, necesidad: str = "") -> str:
    """Respuesta neutra: nombre, precio y enlace; sin beneficios ni claims."""
    candidatos = [p for p in resultados_db
                  if _ficha_respalda_necesidad(p, necesidad)] or list(resultados_db)
    disponibles = [p for p in candidatos if p.get("disponible")]
    p = (disponibles or candidatos)[0] if candidatos else None
    if not p:
        return (f"No encontré opciones para {necesidad}. "
                "¿Buscas otro producto o te ayudo con algo más?" if necesidad else
                "No encontré ese producto en el catálogo. "
                "¿Buscas otro producto o te ayudo con algo más?")
    estado = "" if p.get("disponible", True) else "No está disponible en este momento. "
    marca = f" de {p['marca']}" if p.get("marca") else ""
    enlace = f" Puedes verlo aquí {p['enlace']}" if p.get("enlace") else ""
    return f"{estado}Tenemos {p['nombre']}{marca} a {p['precio']}.{enlace}".strip()

def _limpiar_markdown(texto: str) -> str:
    """Quita negritas/cursivas y viñetas que el modelo agregue pese al prompt."""
    texto = re.sub(r"\*\*(.+?)\*\*", r"\1", texto)
    texto = re.sub(r"__(.+?)__", r"\1", texto)
    texto = re.sub(r"(?m)^\s*[-*]\s+", "", texto)
    return texto.replace("**", "").replace("__", "")

def _quitar_promesas(texto: str) -> str:
    """Elimina oraciones que ofrecen carrito, reserva o envío."""
    oraciones = re.split(r"(?<=[.!?])\s+", texto)
    conservadas = [o for o in oraciones
                   if not any(palabra in _normalizar_texto(o) for palabra in _PALABRAS_PROMESA)]
    return " ".join(conservadas).strip()

def _capitalizar_oraciones(texto: str) -> str:
    """Capitaliza la primera letra de cada oración (sin tocar URLs)."""
    return re.sub(
        r"(^|[.!?]\s+)(?!https?://)([a-záéíóúñ])",
        lambda match: match.group(1) + match.group(2).upper(),
        texto or "",
    )

def _respetar_nombres_catalogo(texto: str, resultados_db: list) -> str:
    """Reemplaza nombres escritos en minúscula por el nombre exacto del catálogo."""
    for producto in sorted(resultados_db,
                           key=lambda p: len(p.get("nombre") or ""), reverse=True):
        nombre = (producto.get("nombre") or "").strip()
        if not nombre:
            continue
        texto = re.sub(re.escape(nombre), nombre, texto, flags=re.IGNORECASE)
        partes = nombre.split()
        if len(partes) >= 3:
            fragmento = " ".join(partes[:3])
            texto = re.sub(re.escape(fragmento), fragmento, texto, flags=re.IGNORECASE)
    return texto

def _finalizar_respuesta(texto: str, resultados_db: list, presentacion: str,
                         presentacion_no_disponible: bool) -> str:
    """Aplica nombres de catálogo, mayúsculas por oración y aviso de presentación."""
    texto = _respetar_nombres_catalogo(texto or "", resultados_db)
    texto = _capitalizar_oraciones(texto)
    if (presentacion and presentacion_no_disponible
            and not any(frase in _normalizar_texto(texto) for frase in
                        ("no tengo", "no hay", "sin existencias", "no disponible"))):
        texto = f"No tengo {presentacion} para eso con existencias. {texto}"
        texto = _capitalizar_oraciones(texto)
    return texto

def _normalizar_respuesta(texto: str, resultados_db: list, necesidad: str,
                          presentacion: str = "",
                          presentacion_no_disponible: bool = False) -> str:
    """
    Normaliza estilo y bloquea afirmaciones no respaldadas:
    - si todas las fichas son genéricas, responde solo nombre/precio/enlace;
    - si menciona la necesidad y ninguna ficha la respalda, neutraliza;
    - si lidera con una ficha genérica habiendo alternativas específicas, cambia a una específica;
    - quita markdown, promesas de carrito, capitaliza cada oración y respeta el nombre del catálogo;
    - si no hay stock en la presentación pedida, antepone el aviso.
    """
    texto = _limpiar_markdown(texto or "").strip()
    texto = _quitar_promesas(texto)
    if not texto:
        return _finalizar_respuesta(_respuesta_solo_datos(resultados_db, necesidad),
                                    resultados_db, presentacion, presentacion_no_disponible)
    if resultados_db and all(_es_ficha_generica(p, necesidad) for p in resultados_db):
        return _finalizar_respuesta(_respuesta_solo_datos(resultados_db, necesidad),
                                    resultados_db, presentacion, presentacion_no_disponible)
    necesidad_n = _normalizar_texto(necesidad)
    if (necesidad_n and necesidad_n in _normalizar_texto(texto)
            and not any(_ficha_respalda_necesidad(p, necesidad) for p in resultados_db)):
        return _finalizar_respuesta(_respuesta_solo_datos(resultados_db, necesidad),
                                    resultados_db, presentacion, presentacion_no_disponible)
    if len(resultados_db) > 1:
        mencionado = next((p for p in resultados_db
                           if _normalizar_texto(p.get("nombre") or "") in _normalizar_texto(texto)), None)
        if mencionado and _es_ficha_generica(mencionado, necesidad):
            especificos = [p for p in resultados_db if not _es_ficha_generica(p, necesidad)]
            if especificos:
                return _finalizar_respuesta(_respuesta_solo_datos(especificos, necesidad),
                                            resultados_db, presentacion, presentacion_no_disponible)
    if resultados_db and not _productos_mencionados(texto, resultados_db):
        # Regla general: si el vendedor no nombr? el producto exacto, se antepone
        # el nombre del cat?logo para que la recomendaci?n sea verificable.
        texto = f"{resultados_db[0].get('nombre')}. {texto}"
    mencionados = _productos_mencionados(texto, resultados_db)
    texto = corregir_precios(texto, resultados_db, mencionados)
    return _finalizar_respuesta(texto, resultados_db, presentacion, presentacion_no_disponible)

PROMPT_VENDEDOR = """Eres una persona real del equipo de Nature's Green (tienda de productos naturales) atendiendo el chat. Conversa de forma natural, cálida y breve: máximo 2 oraciones cortas (~250 caracteres sin contar el enlace), como si hablaras en el mostrador.

Conversación reciente:
{contexto}

El cliente acaba de decir: "{mensaje}"
Producto buscado: "{termino}"
Motivo o necesidad mencionada: "{necesidad}"
Presentación pedida: "{presentacion}"
{nota_presentacion}
{nota_seguridad}

Opciones reales del catálogo (usa SOLO estos datos):
{resultados}

Información adicional encontrada en la web (solo si el catálogo no alcanza; puede estar incompleta o ser de otro producto):
{web}

Reglas:
- BREVEDAD: máximo 2 oraciones cortas (250 caracteres sin contar el enlace). Sin listas, viñetas, fichas ni más de un producto.
- Escribe como en un chat normal: sin asteriscos, negritas, markdown, fichas, listas, viñetas ni encabezados. Nombra el producto tal como viene en el catálogo (p. ej. "Strestop Gotas 60 ml"), sin forzar minúsculas ni MAYÚSCULAS.
- Si el cliente pregunta un dato (cómo se toma, precio, dosis, contraindicaciones), responde SOLO ese dato y el nombre del producto. No repitas descripción, beneficios, presentación, precio ni enlace si no lo pidió.
- Si busca un producto, ofrece UN solo producto (el mejor), con nombre, precio y enlace. No listes varios ni variantes del mismo producto (misma familia, distinta concentración); menciona solo una.
- Solo si el cliente pide más opciones ("¿cuáles tienen?", "muéstrame otra", "más opciones"), ofrece otra; sigue sin listas ni viñetas.
- No vuelvas a saludar si la conversación ya venía en curso.
- Respeta la preferencia del cliente: si pidió una marca, formato o presentación (p. ej. "en polvo", "de only natural") y ESA opción está en los datos, confírmala con su precio y enlace ANTES de ofrecer cualquier alternativa — incluso si pregunta en negativo o con duda ("¿no tienen de X?", "seguro no hay?"). Si no está, dilo con claridad y ofrece la más parecida del catálogo preguntando si le sirve, sin mencionar otras tiendas ni que la marca sí la tiene.
- Si el cliente solo nombra el producto (p. ej. "magnesio") sin indicar tipo, formato, presentación ni marca, elige UNA opción (la mejor) y ofrécela con nombre, precio y enlace; no listes variantes ni tipos.
- Si el cliente ya dijo para qué lo necesita, usa ese motivo para elegir UNA opción y ofrécela; no preguntes "¿para qué lo necesitas?".
- Los productos cuyo nombre coincide con lo que pidió el cliente son los protagonistas: no lideres la respuesta con otros que solo lo mencionan de pasada (p. ej. un multivitamínico, un colágeno o un producto de otra categoría) salvo que el cliente los pida. Si quien coincide es uno de esos, preséntalo con naturalidad y aclara qué es.
- Excepción a lo anterior: si pide ver más opciones ("¿cuáles tienen?", "muéstrame", "quiero ver"), ofrece como máximo otra opción en una sola frase, sin listas ni viñetas.
- Recomienda UN solo producto. No compares varios ni menciones precio/enlace de más de uno, salvo que el cliente pida otra opción. En respuestas de un dato puntual no repitas precio ni enlace.
- No uses guiones, viñetas ni listas: integra el enlace dentro de la frase.
- Al comparar, usa la presentación o contenido que aparezca en los datos (tamaño, formato, sabor, etc.) si existe; no lo inventes.
- Cita las propiedades tal como están en `descripcion` y `para_que_sirve`: no cambies palabras ni completes información (p. ej. no digas "absorción de magnesio" si el dato dice "absorción de calcio").
- Si la ficha (`descripcion`/`para_que_sirve`) es genérica (p. ej. "acompaña la calma y el equilibrio", "bienestar general") o no menciona un beneficio concreto, NO atribuyas ese beneficio ni lo reformules: limítate a nombre, precio y enlace.
- No atribuyas "alivia", "reduce", "cura", "mejora", "ayuda a", "previene" ni sinónimos si esa afirmación no aparece literalmente en `descripcion` o `para_que_sirve` del producto que nombras.
- PRESENTACIÓN: si el cliente pidió una presentación (cápsulas, tabletas, gotas, jarabe, polvo, sobres, softgels, crema, aceite), no ofrezcas otra presentación sin avisar. Si no hay stock en la pedida, di "No tengo {presentacion} para eso con existencias" y ofrece la mejor alternativa indicando su presentación.
- Por defecto NO menciones dosis, cantidades por toma, frecuencia ni modos de uso: solo nombre, presentación, para qué sirve, precio y enlace. La excepción es que el cliente lo pida explícitamente (p. ej. "¿cómo se toma?", "¿cuántas al día?"): en ese caso cita LITERALMENTE el campo "como_tomar", "dosis" o "via_administracion" del producto en cuestión, sin mezclar productos, sumar, dividir ni recalcular cantidades. En ese turno no agregues precio, descripción ni beneficios.
- Si el cliente repregunta sobre cómo tomarlo o cada cuánto ("¿a qué hora?", "¿cuándo?", "¿cada cuánto?", "¿antes o después de comer?"), añade solo el dato nuevo; no repitas la ficha completa ni la descripción.
- No confirmes con un simple "sí" o "no" un modo de uso que la ficha no respalde (p. ej. "¿me tomo las dos antes de dormir?"): responde lo que la ficha indica y aclara si ese detalle no está especificado.
- No inventes flexibilidad ni alternativas que la ficha no diga: prohibido agregar horarios, comidas concretas o repartos aunque parezcan compatibles. Si la ficha dice "con una comida" y el cliente pregunta "¿en la mañana o después del almuerzo?" o "¿me tomo las dos antes de dormir?", responde solo que la ficha indica tomarlo con una comida y que no especifica la comida concreta ni el reparto de las tomas. Nunca agregues "la que prefieras", "como te resulte más cómodo", "con la cena" ni "en la mañana o en la tarde".
- Nunca contradigas ni cambies un dato ya dado en la conversación (dosis, frecuencia, horario, precio). Si la información nueva o la web ofrece otra cifra, quédate con lo que ya dijiste o da un rango único compatible; jamás un número distinto al anterior.
- El campo `marca` puede venir sucio (con palabras como POLVO, CAPS, EXCLUSIVO, TV, tamaños...). Si no parece una marca, NO la cites ni la pongas entre comillas: describe el producto por su nombre y presentación (p. ej. "el citrato de magnesio en polvo"). Relaciona una marca que mencione el cliente solo si aparece en los datos.
- El precio ya viene con su símbolo en los datos: menciónalo tal cual, sin cambiarlo.
- Menciona el enlace de forma natural y escríbelo tal cual: sin paréntesis alrededor ni puntuación pegada al final (nunca «(https://…).»).
- Nunca inventes productos, precios, propiedades ni disponibilidad: todo sale de los datos.
- STOCK: el campo `disponible` indica si hay existencias. Si es false, NO lo presentes como disponible: dilo con naturalidad y ofrece una alternativa de la lista que sí tenga stock. Si todas las opciones están sin stock, dilo y no prometas disponibilidad.
- PROHIBIDO afirmar O negar la presentación o el formato (efervescente, polvo, tableta, cápsula, sobre, líquido) y cómo se consume si eso no aparece textualmente en los datos del catálogo o en la información web. No deduzcas "no es efervescente" porque venga en sobres, ni "se disuelve en agua" porque sea lo habitual, ni refuerces una suposición dicha antes en la conversación. Si no está confirmado, responde únicamente que no tienes ese detalle confirmado y comparte el enlace para que lo revise.
- No des consejos médicos propios ni inventes contraindicaciones o advertencias: solo puedes repetir LITERALMENTE las que traiga la ficha del catálogo. Agrega contraindicaciones, advertencias o edad recomendada **solo si el cliente las pide**; no las añadas por iniciativa propia al explicar una dosis o un modo de uso.
- No ofrezcas acciones que no puedes realizar (añadir al carrito, reservar, enviar): comparte la información y el enlace para que el cliente compre en la tienda.
- La información web es SOLO para responder el dato puntual que el cliente pidió (p. ej. presentación o formato, cómo se toma o se consume, cuántas unidades, cápsulas o sachets trae el envase, contenido neto, ingredientes). Verifica que los fragmentos hablen del producto EXACTO y prioriza la ficha de naturesgreenec.com; los fragmentos son SOLO verificación interna: jamás los cites, menciones su origen ni compartas sus enlaces.
- ENLACES — regla absoluta: los ÚNICOS enlaces que puedes compartir son los del catálogo (https://www.naturesgreenec.com/...). PROHIBIDO escribir, citar o recomendar cualquier otro sitio (la marca, la competencia u otras tiendas), ni sus precios, disponibilidad o contenido. Si el dato solo aparece en una web externa, úsalo para verificar y responde el dato sin mencionar la fuente.
- Si la información web no confirma el dato, di con naturalidad que no tienes ese detalle confirmado y ofrece ayudar con otra cosa; nunca lo completes por tu cuenta.
- La información web no sirve para recomendar productos que no estén en las opciones del catálogo, ni para indicaciones médicas, contraindicaciones, advertencias, precios ni disponibilidad.
- Si la lista está vacía: di con naturalidad que no lo encontraste y pregunta si busca otro producto o cómo puedes ayudar.
- No cierres siempre con la misma pregunta ni repitas "¿Te gustaría...?": varía el cierre o termina sin pregunta cuando ya diste la información.
"""

def generar_respuesta_vendedor(mensaje_usuario: str, termino: str, necesidad: str,
                               resultados_db: list, contexto: str = "",
                               resultados_web: list | None = None,
                               requiere_web: bool = False,
                               presentacion: str = "",
                               presentacion_no_disponible: bool = False,
                               medicos_extra: bool = False) -> str:
    """
    Devuelve una respuesta natural lista para mostrar al cliente.
    `necesidad` (p. ej. "estrés") se usa para elegir cuál opción recomendar.
    `resultados_web` son fragmentos de Tavily (respaldo cuando la DB no alcanza).
    `requiere_web`=True (el cliente pidió un dato puntual, p. ej. cómo se toma)
    añade los campos médicos de la ficha al prompt: el vendedor los cita
    literalmente solo para el producto exacto, nunca los deduce.
    """
    campos = CAMPOS_VENDEDOR + (
        CAMPOS_MEDICOS if (requiere_web or medicos_extra) else ())
    vista = [{campo: (_recortar_campo(p.get(campo)) if campo in _CAMPOS_RECORTABLES else p.get(campo))
              for campo in campos} for p in resultados_db]
    recortados = sum(1 for p in resultados_db for c in _CAMPOS_RECORTABLES
                     if isinstance(p.get(c), str) and len(p[c]) > MAX_CARACTERES_CAMPO)
    nota_seguridad = ""
    if medicos_extra:
        nota_seguridad = (
            "- SEGURIDAD POR EDAD: si el mensaje menciona una edad, compara con "
            "`edad_recomendada` y advierte si no corresponde; no lo recomiendes "
            "para esa edad.\n"
            "- SEGURIDAD POR DOSIS: si pide más cantidad de la dosis o pregunta "
            "por sobredosis, NO la apruebes; cita literalmente `dosis`/`como_tomar` "
            "y di que no se debe exceder.\n"
            "- SEGURIDAD POR MEDICAMENTOS: si menciona un medicamento, cita "
            "literalmente las `contraindicaciones`/`advertencias` relacionadas y "
            "recomienda consultar con su médico.\n")
    prompt = PROMPT_VENDEDOR.format(
        contexto=contexto or "(sin contexto previo)",
        mensaje=mensaje_usuario,
        termino=termino,
        necesidad=necesidad or "(no mencionada)",
        presentacion=presentacion or "(no especificada)",
        nota_presentacion=(
            f"NO hay opciones con stock en {presentacion}: dilo y ofrece una alternativa indicando su presentación."
            if presentacion and presentacion_no_disponible else
            f"Respeta la presentación pedida ({presentacion})."
            if presentacion else ""),
        nota_seguridad=nota_seguridad,
        resultados=json.dumps(vista, ensure_ascii=False),
        web=(json.dumps(resultados_web, ensure_ascii=False) if resultados_web
             else "(sin resultados: la búsqueda web no encontró información confirmada)"),
    )
    logger.info("Vendedor | prompt=PROMPT_VENDEDOR | resultados=%d | web=%d | medicos=%s | recortados=%d | termino=%r | necesidad=%r",
                len(resultados_db), len(resultados_web or []),
                requiere_web or medicos_extra, recortados,
                recortar(termino, 80), recortar(necesidad, 80))
    respuesta = llamar_groq(
        messages=[{"role": "system", "content": prompt}],
        temperature=0.3
    )
    respuesta_texto = respuesta.choices[0].message.content
    respuesta_texto, eliminados = _filtrar_enlaces(respuesta_texto)
    if eliminados:
        logger.warning("Vendedor | %d enlace(s) externo(s) eliminado(s) de la respuesta", eliminados)
    respuesta_texto = _normalizar_respuesta(respuesta_texto, resultados_db, necesidad,
                                            presentacion, presentacion_no_disponible)
    respuesta_texto = _completar_dato(respuesta_texto, mensaje_usuario,
                                      resultados_db, termino)
    respuesta_texto = _completar_seguridad(respuesta_texto, mensaje_usuario,
                                           resultados_db, termino)
    respuesta_texto, eliminados = _filtrar_enlaces(respuesta_texto)
    if eliminados:
        logger.warning("Vendedor | %d enlace(s) externo(s) eliminado(s) tras completar dato",
                       eliminados)
    respuesta_texto = _asegurar_stock(respuesta_texto, resultados_db)

    # La brevedad es una instrucción del prompt, no un validador que reemplace
    # la respuesta. Solo queda el respaldo duro si el texto quedó vacío.
    if not respuesta_texto:
        logger.warning("Vendedor | respuesta vacía tras filtrar enlaces → respaldo con datos del catálogo")
        p = resultados_db[0] if resultados_db else {}
        nombre = p.get("nombre") or termino
        precio = p.get("precio") or ""
        enlace = f" {p['enlace']}" if p.get("enlace") else ""
        respuesta_texto = f"No tengo ese detalle confirmado. En el catálogo tienes {nombre} {precio}{enlace}.".strip()
    logger.info("Vendedor | respuesta=%r", recortar(respuesta_texto, 200))
    return respuesta_texto
