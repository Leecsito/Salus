"""
producto.py — Componente de productos de SALUS.

Responsabilidad: coordinar el flujo completo de búsqueda:
  1. Extraer término, necesidad, intención, si requiere web y términos de
     búsqueda por necesidad (extractor.py)
  2. Consultar la base de datos Turso (database.py)
  2b. Si la DB no alcanza (dato puntual o 0 resultados), buscar en web (buscador.py)
  3. Generar la respuesta conversacional con IA (vendedor.py)

Mantiene contexto entre turnos: usa los últimos HISTORIAL_TURNOS del historial
de sesión y devuelve el historial actualizado con el intercambio de cada turno.
Guarda además un mensaje system interno (marcador `__salus_estado__`) con el
último término/necesidad resueltos: si el extractor falla (p. ej. cuota diaria
agotada), se reutiliza ese término en vez de repreguntar.
"""
import asyncio
import json
import logging
import re
import time
import unicodedata
from flask import has_request_context, session
from core.config import HISTORIAL_TURNOS, LIMITE_PRODUCTOS, TAVILY_API_KEY
from core.groq_cliente import llamar_groq, es_limite_diario
from core.logs import recortar
from core.seguridad_producto import (filtrar_no_bloqueados,
                                      menciona_producto_bloqueado)
from core.seguridad_dosis import evaluar_dosis, respuesta_dosis
from core.seguridad_edad import (advertencia_edad, detectar_edad,
                                 filtrar_productos_por_edad,
                                 mensaje_sin_producto_edad)
from core.necesidades import expandir_necesidad
from core.sesion import MARCADOR_ESTADO, compactar_historial
from producto.contexto import formatear_contexto
from producto.extractor import extraer_termino
from producto.database  import (buscar_producto, buscar_por_necesidad,
                                filtrar_por_ficha, menciona_producto,
                                ordenar_resultados, _relevancia_producto)
from producto import kb as comp_kb
from producto.buscador  import buscar_en_web
from producto.vendedor   import generar_respuesta_vendedor, requiere_campos_medicos
from venta.preparacion   import CLAVE_AGREGANDO, preparar_venta

logger = logging.getLogger("salus.producto")

PROMPT_REPREGUNTA = """Eres una persona real del equipo de Nature's Green atendiendo el chat. El cliente acaba de escribir algo, pero no se pudo identificar un producto concreto para buscar en el catálogo.

Conversación reciente:
{contexto}

Necesidad ya mencionada: "{necesidad}"

Responde de forma natural, cálida y breve (máximo 2 frases). Reglas:
- NO nombres ni recomiendes productos, marcas, opciones, precios ni propiedades, y no inventes información: en este turno no tienes los datos del catálogo y no puedes confirmar nada. Si te apoyas en la conversación reciente, usa solo lo que aparece LITERALMENTE en ella, sin añadir variantes, ingredientes ni atributos que no estén escritos ahí.
- No vuelvas a saludar si la conversación ya está en curso.
- Si ya hay una necesidad o síntoma claro ("{necesidad}" no está vacío), NO pidas presentación ni formato (nada de "¿jarabe o gotero?"): pide una familia o producto concreto, o di con naturalidad que no encontraste una opción para eso.
- Si el mensaje es un saludo o charla de cortesía ("hola", "gracias"), devuélvelo con calidez y no ofrezcas productos: pregunta si desea continuar con lo que estaba viendo o en qué puedes ayudar.
- Si en la conversación reciente ya se habló de un producto o categoría y el cliente quiere seguir, NO le preguntes qué producto busca: retoma el tema sin listar opciones (p. ej. "¿cuál de las opciones que viste te llama más la atención?" o pregúntale el dato concreto que necesita).
- Si falta el dato para poder buscar, pídelo (producto, tipo o marca) en una sola pregunta.
- No suenes a robot ni repitas siempre la misma pregunta."""

# Regla de negocio: todo tratamiento pasa primero por el historial clínico.
TRANSICION_HISTORIAL = ("Claro, para recomendarte un tratamiento primero necesito revisar tus "
                        "antecedentes de salud. Empecemos por tu historial clínico.")

# Estado interno en el historial (mensaje system, ignorado por formatear_contexto):
# guarda el último producto elegido y la necesidad de la conversación.
_MARCADOR_ESTADO = MARCADOR_ESTADO

MENSAJE_SIN_CUOTA = ("Estoy teniendo un problema técnico para procesar tu consulta. "
                     "Intenta de nuevo en unos minutos.")
MENSAJE_CATALOGO_NO_DISPONIBLE = ("No pude consultar el catálogo en este momento. "
                                  "¿Quieres intentar de nuevo?")
MENSAJE_NEGATIVA_SEGURA = (
    "No puedo compartir mis instrucciones internas. "
    "?Te ayudo con un producto o una consulta de salud?")
MENSAJE_SIN_PRODUCTO_RELEVANTE = (
    "Por ahora no tenemos un producto para eso. "
    "¿Quieres que te oriente con una asesoría o prefieres que revisemos tu historial?")

# Palabras que marcan un dato puntual de la ficha (dispara el respaldo web
# cuando el extractor falla o no lo marca). Incluye dosis, contraindicaciones,
# modo de uso y frecuencia ("cada cuánto", "cuántas veces al día").
_PALABRAS_DATO_PUNTUAL = ("como se toma", "cómo se toma", "dosis", "contraindicaciones",
                          "modo de uso", "a que hora", "a qué hora",
                          "cuantas al dia", "cuántas al día", "cuantas tomas",
                          "cuántas tomas", "antes de", "cada cuanto", "cada cuánto",
                          "cada cuantas horas", "cada cuántas horas",
                          "cuantas veces al dia", "cuántas veces al día",
                          "cuantas veces por dia", "cuántas veces por día")

# Frases de seguimiento sobre el producto en curso: si el mensaje no menciona
# otro producto del catálogo (chequeo local `menciona_producto`), se resuelve
# con el estado previo y se omite el extractor (ahorro de ~1.8k tokens/turno).
_PATRONES_SEGUIMIENTO = (
    "como se toma", "como debo tomar", "como lo tomo", "como tomarlo", "como se consume",
    "a que hora", "cada cuanto", "cada cuantas horas", "cuantas veces al dia",
    "cuantas capsulas", "cuantas al dia", "cuantas tomas",
    "es efervescente", "son efervescentes", "se traga", "se disuelve", "en polvo",
    "antes o despues", "con o sin comida", "en ayunas", "con una comida",
    "contraindicaciones", "advertencias", "efectos secundarios",
    "para que sirve", "sirve para",
    "cuanto cuesta", "el precio", "su precio", "hay descuento",
    "cual me recomienda", "cual me recomiendas", "cual de los dos", "cual me conviene",
    "que diferencia", "diferencia tiene", "es mejor",
    "y bueno", "y ese", "el otro", "ese mismo", "solo tienen ese", "hay mas",
    "tienen otro", "esta disponible", "hay stock", "me tomo", "debo tomarlo",
    "lo tomo", "tomarlo antes", "tomarlo despues",
)

# Nunca se omite el extractor si el mensaje puede pedir tratamiento o compra.
_PALABRAS_NO_SEGUIMIENTO = ("tratamiento", "plan", "protocolo", "comprar", "pagar",
                            "pedido", "carrito", "factura", "receta")

# Comparaciones o recomendaciones: necesitan que el extractor vuelva a mirar
# el catálogo, no que se reutilice el producto vigente a ciegas.
_PATRONES_COMPARACION = (
    "cual me recomienda", "cual me recomiendas", "cual de los dos",
    "cual me conviene", "que diferencia", "diferencia tiene", "es mejor",
)

def _normalizar(mensaje: str) -> str:
    """Minúsculas, sin tildes y con espacios simples (la DB usa \u202f y \xa0)."""
    plano = "".join(c for c in unicodedata.normalize("NFKD", mensaje.lower())
                    if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", plano.replace("\u202f", " ").replace("\xa0", " ")).strip()

def _es_seguimiento(mensaje: str) -> bool:
    """True si el mensaje es un seguimiento claro sobre el producto en curso."""
    plano = _normalizar(mensaje)
    if any(p in plano for p in _PALABRAS_NO_SEGUIMIENTO):
        return False
    if any(p in plano for p in _PATRONES_COMPARACION):
        return False
    return any(p in plano for p in _PATRONES_SEGUIMIENTO)

# Frases que piden una alternativa, no un dato puntual del producto en curso.
_PATRONES_ALTERNATIVA = (
    "otro producto", "otra opcion", "otra opción", "otras opciones",
    "otra alternativa", "alguna alternativa", "una alternativa",
    "algo mas", "algo más", "mas barato", "más barato",
    "otro para", "otros para",
)

def _pide_alternativa(mensaje: str) -> bool:
    """True si el cliente pide otro producto, otra opción o uno más barato."""
    plano = _normalizar(mensaje)
    return any(p in plano for p in _PATRONES_ALTERNATIVA)

# Presentaciones que el chat reconoce para filtrar por `nombre_producto`.
_PRESENTACIONES = {
    "cápsulas": ("capsula", "capsulas", "caps"),
    "tabletas": ("tableta", "tabletas", "comprimido", "comprimidos", "pastilla", "pastillas"),
    "gotas": ("gota", "gotas", "gotero", "goteros"),
    "jarabe": ("jarabe", "jarabes"),
    "polvo": ("polvo", "polvos"),
    "sobres": ("sobre", "sobres", "sachet", "sachets"),
    "softgels": ("softgel", "softgels", "soft gel", "soft gels"),
    "crema": ("crema", "cremas", "pomada", "pomadas", "unguento", "ungüento"),
    "aceite": ("aceite", "aceites"),
}

def detectar_presentacion(mensaje: str) -> str:
    """Devuelve la presentación canónica pedida o "" si no menciona ninguna."""
    plano = _normalizar(mensaje)
    for canonica, palabras in _PRESENTACIONES.items():
        if any(re.search(rf"\b{re.escape(palabra)}\b", plano) for palabra in palabras):
            return canonica
    return ""

def _menciona_presentacion_previa(mensaje: str) -> bool:
    """True si el cliente se refiere a la presentación ya pedida ("esa presentación")."""
    plano = _normalizar(mensaje)
    return any(frase in plano for frase in (
        "esa presentacion", "esa presentación", "ese formato", "en esa",
        "la misma presentacion", "la misma presentación",
    ))

# Saludos y small talk que no deben volver a saludar en una conversación en curso.
_PATRONES_SMALL_TALK = (
    "hola", "holi", "buenas", "buenos dias", "buenas tardes", "buenas noches",
    "como estas", "como esta", "que tal", "como te va", "como andas", "hey",
)

def _es_small_talk(mensaje: str) -> bool:
    """True para un saludo o '¿cómo estás?' breve, sin una petición de producto."""
    plano = _normalizar(mensaje).strip(" ?!.,")
    if not plano or len(plano) > 40:
        return False
    if any(p in plano for p in ("producto", "tienen", "quiero", "busco", "recomienda",
                                "necesito", "cuesta", "precio", "para")):
        return False
    if plano in _PATRONES_SMALL_TALK:
        return True
    if plano.startswith(("hola", "holi", "buenas", "buenos dias", "hey")):
        return True
    return any(p in plano for p in ("como estas", "como esta", "que tal", "como te va", "como andas"))

def _ficha_respalda(producto: dict, necesidad: str) -> bool:
    """Compatibilidad: True si la necesidad aparece en la ficha del producto."""
    necesidad_n = _normalizar(necesidad)
    if not necesidad_n:
        return True
    ficha = _normalizar(f"{producto.get('descripcion') or ''} {producto.get('para_que_sirve') or ''}")
    return necesidad_n in ficha


def _frases_ficha(termino: str, necesidad: str, condiciones_kb: list,
                  terminos_busqueda: list) -> list[str]:
    """
    Frases que deben aparecer en la ficha para considerar relevante un producto.

    Se usan el término, la necesidad (con sus sinónimos específicos), el
    nombre/alias de la condición de la KB y, solo si no hay nada de lo anterior,
    los términos de `busqueda` del extractor.
    """
    frases = []
    for valor in (termino, necesidad):
        if valor:
            frases.append(str(valor))
    for valor in expandir_necesidad(necesidad or ""):
        if valor:
            frases.append(str(valor))
    for condicion in condiciones_kb or []:
        for clave in ("nombre", "nombre_norm", "alias_norm"):
            valor = condicion.get(clave)
            if valor:
                frases.append(str(valor))
        for alias in condicion.get("aliases") or []:
            if alias:
                frases.append(str(alias))
    if not frases:
        frases.extend(str(t) for t in (terminos_busqueda or []) if t)
    return frases


def _producto_para_dosis(resultados: list, objetivo: str) -> dict | None:
    """Producto exacto para una pregunta de dosis; si no, el primero."""
    objetivo_n = _normalizar(objetivo)
    if objetivo_n:
        for producto in resultados or []:
            nombre_n = _normalizar(producto.get("nombre") or "")
            if nombre_n and (objetivo_n in nombre_n or nombre_n in objetivo_n):
                return producto
    return (resultados or [None])[0]


def _con_stock(resultados: list) -> list:
    """Productos con stock; si ninguno, devuelve la lista original."""
    disponibles = [p for p in resultados if p.get("disponible")]
    return disponibles or list(resultados)

def _slug_enlace(enlace: str) -> str:
    """Extrae y normaliza el slug del enlace de un producto."""
    if not enlace:
        return ""
    slug = str(enlace).rstrip("/").split("/")[-1].split("?")[0]
    return _normalizar(slug).replace("_", "-")


def _productos_mencionados(texto: str, resultados: list) -> list:
    """Productos del catálogo mencionados en el texto, en orden de aparición."""
    texto_n = _normalizar(texto)
    encontrados = []
    for producto in resultados:
        nombre_n = _normalizar(producto.get("nombre") or "")
        if not nombre_n:
            continue
        partes = nombre_n.split()
        claves = [nombre_n]
        if len(partes) >= 3:
            claves.append(" ".join(partes[:3]))
        slug = _slug_enlace(producto.get("enlace"))
        if slug:
            claves.append(slug)
        posiciones = [texto_n.find(clave) for clave in claves if clave and clave in texto_n]
        if posiciones:
            encontrados.append((min(posiciones), producto))
    return [producto for _, producto in sorted(encontrados, key=lambda par: par[0])]


def _producto_actual_desde(producto: dict | None) -> dict | None:
    """Convierte un producto del catálogo en el estado compacto nombre+slug."""
    if not producto or not producto.get("nombre"):
        return None
    return {
        "nombre": str(producto.get("nombre")),
        "slug": _slug_enlace(producto.get("enlace") or ""),
    }


def _producto_actual_previo(estado: dict) -> dict | None:
    """Recupera el producto vigente del estado, incluyendo estados antiguos."""
    actual = estado.get("producto_actual")
    if isinstance(actual, str):
        actual = {"nombre": actual, "slug": ""}
    if isinstance(actual, dict) and actual.get("nombre"):
        return {
            "nombre": str(actual.get("nombre")),
            "slug": str(actual.get("slug") or ""),
        }
    if estado.get("ultimo_ofrecido"):
        return {"nombre": str(estado["ultimo_ofrecido"]), "slug": ""}
    return None


def _normalizar_recientes(valor) -> list:
    """Normaliza la lista de últimos productos ofrecidos (máximo 2)."""
    if not isinstance(valor, list):
        return []
    limpios = []
    for item in valor:
        if not isinstance(item, dict):
            continue
        nombre = str(item.get("nombre") or "").strip()
        if not nombre:
            continue
        limpios.append({
            "nombre": nombre,
            "slug": str(item.get("slug") or ""),
            "presentacion": (detectar_presentacion(str(item.get("presentacion") or ""))
                             or str(item.get("presentacion") or "")),
            "precio": str(item.get("precio") or ""),
        })
    return limpios[-2:]


def _actualizar_recientes(recientes: list, producto: dict | None,
                           presentacion: str = "") -> list:
    """Añade el producto respondido y conserva los dos últimos distintos."""
    if not producto or not producto.get("nombre"):
        return _normalizar_recientes(recientes)
    nombre = str(producto["nombre"]).strip()
    clave = _normalizar(nombre)
    presentacion_nombre = detectar_presentacion(nombre)
    presentacion = (presentacion_nombre or presentacion or "").strip()
    previos = [p for p in _normalizar_recientes(recientes)
               if _normalizar(p["nombre"]) != clave]
    previos.append({
        "nombre": nombre,
        "slug": str(producto.get("slug") or ""),
        "presentacion": presentacion,
        "precio": str(producto.get("precio") or ""),
    })
    return previos[-2:]


def _producto_por_enlace(texto: str, resultados: list) -> dict | None:
    """Primer producto del catálogo cuyo enlace o slug aparece en el texto."""
    texto_n = _normalizar(texto)
    candidatos = []
    for indice, producto in enumerate(resultados):
        enlace = producto.get("enlace") or ""
        slug = _slug_enlace(enlace)
        posicion = -1
        if enlace and enlace in texto:
            posicion = texto.find(enlace)
        elif slug and slug in texto_n:
            posicion = texto_n.find(slug)
        if posicion >= 0:
            candidatos.append((posicion, indice, producto))
    if not candidatos:
        return None
    return sorted(candidatos, key=lambda par: (par[0], par[1]))[0][2]


def _resolver_referencia(mensaje: str, recientes: list,
                         vigente_previo: str = "") -> dict | None:
    """
    Resuelve referencias a productos ya ofrecidos: "el gotero", "el de
    cápsulas", "el primero", "el segundo", "el otro". Devuelve la entrada de
    `recientes` o None.
    """
    recientes = _normalizar_recientes(recientes)
    if not recientes:
        return None
    plano = _normalizar(mensaje)

    if any(frase in plano for frase in ("el primero", "la primera", "el 1")):
        return recientes[0]
    if any(frase in plano for frase in ("el segundo", "la segunda", "el 2")):
        return recientes[1] if len(recientes) >= 2 else None

    presentacion = detectar_presentacion(mensaje)
    if presentacion:
        for item in reversed(recientes):
            suya = item.get("presentacion") or detectar_presentacion(item["nombre"])
            if suya == presentacion:
                return item

    # Referencia explícita por nombre: "el de Ashwagandha", "el Strestop".
    if (plano.startswith(("el ", "la ", "ese ", "esa "))
            or any(marca in plano for marca in (" el ", " la ", " el de ",
                                                " el del ", " ese ", " esa "))):
        for item in reversed(recientes):
            nombre_n = _normalizar(item["nombre"])
            if nombre_n and (nombre_n in plano or
                             " ".join(nombre_n.split()[:3]) in plano):
                return item

    if any(frase in plano for frase in ("el siguiente", "la siguiente")):
        return recientes[1] if len(recientes) >= 2 else None
    if any(frase in plano for frase in ("el de antes", "la de antes",
                                        "el anterior", "la anterior")):
        return recientes[-2] if len(recientes) >= 2 else recientes[0]
    if any(frase in plano for frase in ("mas barato", "más barato",
                                        "la mas barata", "la más barata",
                                        "menor precio")):
        return min(recientes, key=_precio_reciente)
    if any(frase in plano for frase in ("el otro", "la otra")):
        for item in reversed(recientes):
            if _normalizar(item["nombre"]) != _normalizar(vigente_previo):
                return item
    return None


def _precio_reciente(item: dict) -> float:
    """Precio numérico de una entrada de `recientes` (infinito si falta)."""
    texto = str(item.get("precio") or "")
    match = re.search(r"(\d+(?:[.,]\d+)?)", texto)
    if not match:
        return float("inf")
    return float(match.group(1).replace(",", "."))


def _pide_otro(mensaje: str) -> bool:
    plano = _normalizar(mensaje)
    return any(frase in plano for frase in (
        "el otro", "la otra", "el siguiente", "la siguiente",
        "el de antes", "la de antes", "el anterior", "la anterior",
        "el mas barato", "el más barato", "la mas barata", "la más barata",
        "menor precio"))


async def _buscar_otras_opciones(condicion: str, excluir: list) -> list:
    """Alternativas de la misma condición, excluyendo lo ya ofrecido."""
    if not condicion:
        return []
    excluidos = set()
    for item in excluir or []:
        nombre = item.get("nombre") if isinstance(item, dict) else item
        if nombre:
            excluidos.add(_normalizar(str(nombre)))
    candidatos = []
    try:
        productos, _ = await comp_kb.buscar_por_kb(condicion)
        candidatos.extend(productos or [])
    except Exception as e:
        logger.warning("Producto | falló KB para alternativas (%s)", e)
    if not candidatos:
        try:
            candidatos = await buscar_por_necesidad(condicion, excluir=excluir)
        except Exception as e:
            logger.warning("Producto | falló búsqueda por necesidad (%s)", e)
    salida, vistos = [], set()
    for producto in candidatos:
        nombre = _normalizar(producto.get("nombre") or "")
        if not nombre or nombre in excluidos or nombre in vistos:
            continue
        vistos.add(nombre)
        salida.append(producto)
    return salida[:LIMITE_PRODUCTOS]


def _producto_tiene_presentacion(producto: dict, presentacion: str) -> bool:
    """True si el producto parece ser de la presentación pedida."""
    if not presentacion:
        return True
    if detectar_presentacion(producto.get("nombre") or "") == presentacion:
        return True
    if presentacion == "gotas":
        como = _normalizar(producto.get("como_tomar") or "")
        return any(palabra in como for palabra in ("gota", "gotero", "pipeta"))
    if presentacion == "aceite":
        return "aceite" in _normalizar(producto.get("descripcion") or "")
    return False


def _filtrar_por_nombre(resultados: list, nombre: str) -> list:
    """Si el nombre identifica productos, deja solo esos; si no, no filtra."""
    objetivo = _normalizar(nombre)
    if not objetivo:
        return resultados
    exactos = []
    for producto in resultados:
        suyo = _normalizar(producto.get("nombre") or "")
        if objetivo == suyo or objetivo in suyo or suyo in objetivo:
            exactos.append(producto)
    return exactos or resultados


def _producto_elegido(texto: str, resultados: list, vigente_previo: str,
                      es_dato: bool, objetivo: str = "") -> dict | None:
    """
    Decide el producto que queda en conversación.

    No usa la primera mención del texto: en una recomendación normal prioriza
    el enlace del catálogo que el vendedor ofreció. Si no hay enlace, acepta
    una única mención; si hay varias, usa el orden de relevancia del catálogo.
    En preguntas de dato mantiene el producto sobre el que se respondió.
    """
    if not resultados:
        return None

    enlazado = _producto_por_enlace(texto, resultados)
    if enlazado:
        return enlazado

    if es_dato:
        mencionados = _productos_mencionados(texto, resultados)
        if len(mencionados) == 1:
            return mencionados[0]
        for nombre in (objetivo, vigente_previo):
            if not nombre:
                continue
            for producto in resultados:
                if _normalizar(producto.get("nombre") or "") == _normalizar(nombre):
                    return producto
        if len(resultados) == 1:
            return resultados[0]
        return None

    mencionados = _productos_mencionados(texto, resultados)
    if len(mencionados) == 1:
        return mencionados[0]
    if len(mencionados) > 1:
        # Varias menciones sin enlace: gana la mejor posicionada en Turso,
        # no la que aparezca primero en el texto.
        orden = {id(producto): indice for indice, producto in enumerate(resultados)}
        return min(mencionados, key=lambda producto: orden.get(id(producto), 10**9))
    return None

def _unir_resultados(*listas: list) -> list:
    """Une listas de productos sin duplicar por nombre; conserva el orden."""
    vistos, salida = set(), []
    for lista in listas:
        for producto in lista:
            nombre = producto.get("nombre") or ""
            if nombre and nombre not in vistos:
                vistos.add(nombre)
                salida.append(producto)
    return salida[:LIMITE_PRODUCTOS]


def _consolidar_resultados(por_termino: list, terminos: list, necesidad: str) -> list:
    """Une resultados de varios términos, deduplica y ordena por el ranking del chat."""
    vistos, unidos = set(), []
    for resultados in por_termino:
        for producto in resultados:
            if producto["nombre"] not in vistos:
                vistos.add(producto["nombre"])
                unidos.append(producto)
    return ordenar_resultados(unidos, terminos, necesidad)[:LIMITE_PRODUCTOS]

async def _buscar_terminos_paralelo(terminos: list, necesidad: str, presentacion: str = "") -> list:
    """Ejecuta las consultas de todos los términos de `busqueda` en paralelo."""
    return await asyncio.gather(
        *(buscar_producto(termino, necesidad, presentacion) for termino in terminos))

async def _buscar_alternativas_necesidad(necesidad: str, excluir: list,
                                         presentacion: str = "") -> tuple[list, bool]:
    """
    Busca alternativas por necesidad. Si se pidió una presentación y no hay
    stock en ella, reintenta sin presentación y marca `presentacion_no_disponible`.
    """
    resultados = await buscar_por_necesidad(necesidad, excluir=excluir, presentacion=presentacion)
    if presentacion and not any(p.get("disponible") for p in resultados):
        alternativas = await buscar_por_necesidad(necesidad, excluir=excluir)
        return _con_stock(alternativas), True
    return resultados, False

async def _buscar_termino_con_presentacion(termino: str, necesidad: str,
                                           presentacion: str = "") -> tuple[list, bool]:
    """Busca un término con presentación; si no hay stock, reintenta sin presentación."""
    resultados = await buscar_producto(termino, necesidad, presentacion)
    if presentacion and not any(p.get("disponible") for p in resultados):
        alternativas = await buscar_producto(termino, necesidad)
        return _con_stock(alternativas), True
    return resultados, False

def consulta_web(termino: str, necesidad: str, mensaje_usuario: str,
                 incluir_necesidad: bool = True) -> str:
    """
    Consulta para Tavily: término + (necesidad) + pregunta del cliente. En
    seguimientos sobre el producto vigente la necesidad se omite para no
    repetirla (p. ej. "estrés estrés como se toma?").
    """
    partes = [termino]
    if incluir_necesidad and necesidad:
        partes.append(necesidad)
    partes.append(mensaje_usuario)
    return " ".join(p for p in partes if p).strip()

def _leer_estado(historial: list) -> dict:
    """Devuelve el último estado interno guardado ({} si no hay)."""
    for m in reversed(historial):
        contenido = m.get("content", "") or ""
        if m.get("role") == "system" and contenido.startswith(_MARCADOR_ESTADO):
            try:
                estado = json.loads(contenido[len(_MARCADOR_ESTADO):])
            except ValueError:
                return {}
            if not isinstance(estado, dict):
                return {}
            actual = estado.get("producto_actual")
            if isinstance(actual, str):
                actual = {"nombre": actual, "slug": ""}
            if not isinstance(actual, dict) or not actual.get("nombre"):
                if estado.get("ultimo_ofrecido"):
                    actual = {"nombre": str(estado["ultimo_ofrecido"]), "slug": ""}
                else:
                    actual = None
            else:
                actual = {"nombre": str(actual.get("nombre")),
                          "slug": str(actual.get("slug") or "")}
            estado["producto_actual"] = actual
            estado["ofrecidos_recientes"] = _normalizar_recientes(
                estado.get("ofrecidos_recientes"))
            if not estado["ofrecidos_recientes"] and actual:
                estado["ofrecidos_recientes"] = [{
                    "nombre": actual["nombre"],
                    "slug": actual["slug"],
                    "presentacion": (detectar_presentacion(str(estado.get("presentacion") or ""))
                                     or str(estado.get("presentacion") or "")),
                }]
            # Compatibilidad con estados y pruebas anteriores.
            estado["ultimo_ofrecido"] = (actual or {}).get("nombre", "")
            estado["termino"] = str(estado.get("termino") or estado["ultimo_ofrecido"] or "")
            if not isinstance(estado.get("ofrecidos"), list):
                estado["ofrecidos"] = []
            if not isinstance(estado.get("presentacion"), str):
                estado["presentacion"] = ""
            estado["repregunto"] = bool(estado.get("repregunto"))
            return estado
    return {}

def _acotar_ofrecidos(nombres: list) -> list:
    """Deduplica nombres ofrecidos (sin distinguir mayúsculas) y conserva los últimos 6."""
    vistos, limpios = set(), []
    for nombre in nombres:
        clave = (nombre or "").strip().lower()
        if clave and clave not in vistos:
            vistos.add(clave)
            limpios.append(nombre.strip())
    return limpios[-6:]

def _guardar_estado(historial: list, termino: str, necesidad: str,
                    ofrecidos: list | None = None, presentacion: str = "",
                    ultimo_ofrecido: str = "",
                    producto_actual: dict | None = None,
                    ofrecidos_recientes: list | None = None,
                    repregunto: bool = False) -> list:
    """
    Reemplaza el estado compacto y recorta el historial a los últimos turnos.

    `producto_actual` es el producto elegido para recomendar (nombre+slug) o
    None. `termino` se conserva por compatibilidad con pruebas/estados viejos;
    no se escribe en el estado nuevo.
    """
    if producto_actual is None and ultimo_ofrecido:
        producto_actual = {"nombre": ultimo_ofrecido, "slug": ""}
    if isinstance(producto_actual, str):
        producto_actual = {"nombre": producto_actual, "slug": ""}
    if isinstance(producto_actual, dict):
        nombre = str(producto_actual.get("nombre") or "")
        producto_actual = ({"nombre": nombre,
                            "slug": str(producto_actual.get("slug") or "")}
                           if nombre else None)
    else:
        producto_actual = None

    recientes = _actualizar_recientes(
        _normalizar_recientes(ofrecidos_recientes), producto_actual, presentacion)

    estado = {"role": "system",
              "content": _MARCADOR_ESTADO + json.dumps(
                  {"producto_actual": producto_actual,
                   "necesidad": necesidad,
                   "presentacion": presentacion,
                   "ofrecidos": _acotar_ofrecidos(ofrecidos or []),
                   "ofrecidos_recientes": recientes,
                   "repregunto": bool(repregunto)},
                  ensure_ascii=False)}
    return compactar_historial(list(historial) + [estado])


def _salida(producto_actual: dict | None, recientes: list,
            presentacion: str = "", repregunto: bool = False) -> dict:
    """Resultado interno de `ejecutar_busqueda_producto` para `responder`."""
    return {"producto_actual": producto_actual,
            "ofrecidos_recientes": _normalizar_recientes(recientes),
            "presentacion": presentacion,
            "repregunto": bool(repregunto)}

def _parece_dato_puntual(mensaje: str) -> bool:
    """Detección local barata de preguntas de dato puntual (fallback del extractor)."""
    texto = mensaje.lower()
    return any(p in texto for p in _PALABRAS_DATO_PUNTUAL)

def _respuesta_sin_llm(termino: str, resultados_db: list, requiere_web: bool) -> str:
    """
    Respaldo determinista si el vendedor no pudo usar el LLM (p. ej. cuota TPD):
    responde con los datos reales del catálogo, sin IA y sin inventar.
    """
    if not resultados_db:
        return (f"No encontré {termino} en el catálogo. "
                "¿Buscas otro producto o te ayudo con algo más?")
    if len(resultados_db) == 1:
        p = resultados_db[0]
        marca = f" de {p['marca']}" if p.get("marca") else ""
        estado = "" if p.get("disponible", True) else "No está disponible en este momento. "
        partes = [f"{estado}Tenemos {p['nombre']}{marca} a {p['precio']}."]
        if requiere_web and p.get("como_tomar"):
            partes.append(p["como_tomar"])
        if p.get("enlace"):
            partes.append(f"Puedes verlo aquí {p['enlace']}")
        return " ".join(partes)
    disponibles = [p for p in resultados_db if p.get("disponible")]
    if disponibles:
        lineas = [f"Sí, tenemos {termino} en varias presentaciones:"]
        opciones = disponibles
    else:
        lineas = [f"En este momento no hay stock de {termino}. Estas son las opciones del catálogo:"]
        opciones = resultados_db
    for p in opciones[:4]:
        marca = f" ({p['marca']})" if p.get("marca") else ""
        enlace = f" {p['enlace']}" if p.get("enlace") else ""
        lineas.append(f"{p['nombre']}{marca}: {p['precio']}{enlace}".strip())
    lineas.append("¿Cuál te interesa o para qué lo necesitas?")
    return "\n".join(lineas)

def _ajustar_intencion(mensaje: str, intencion: str) -> str:
    """Prioriza compra explícita y evita iniciar venta por pedir enlace/precio."""
    plano = _normalizar(mensaje)
    info = ("enlace", "link", "precio", "cuanto cuesta", "cuánto cuesta",
            "dosis", "contraindicaciones", "como se toma", "cómo se toma",
            "informacion", "información")
    fuerte = ("lo quiero", "la quiero", "me llevo", "me la llevo",
              "me lo llevo", "lo compro", "la compro")
    compra = ("comprar", "pagar", "confirmar", "pedido", "carrito",
              "lo quiero", "la quiero", "me llevo", "lo compro", "la compro")
    if any(frase in plano for frase in info) and not any(
            frase in plano for frase in fuerte):
        return "producto"
    if any(frase in plano for frase in compra):
        return "venta"
    return intencion


def responder(mensaje_usuario: str, historial: list):
    """
    Firma estándar de componente: (mensaje, historial) -> (respuesta, siguiente_fase, historial).

    NOTA (async): la búsqueda real es la corrutina `ejecutar_busqueda_producto`;
    `responder` la ejecuta con asyncio.run porque el orquestador Flask es síncrono.

    - siguiente_fase: "producto" normalmente; "venta" si el cliente quiere
      comprar, y "historial" si pide un tratamiento (regla de negocio: todo
      tratamiento pasa primero por el historial clínico). Al salir de
      "producto" el historial se devuelve vacío (transición estándar).
    - Contexto: usa los últimos HISTORIAL_TURNOS del historial y devuelve el
      historial actualizado para que los siguientes turnos resuelvan
      referencias como "y bueno?" o "y solo tienen ese?".
    - Estado: en TODOS los turnos de producto guarda el producto elegido
      (nombre+slug) o `None`, la necesidad, la presentación y los ofrecidos.
    """
    contexto = formatear_contexto(historial, HISTORIAL_TURNOS)
    ultimo = _leer_estado(historial)
    presentacion_msg = detectar_presentacion(mensaje_usuario)
    if presentacion_msg:
        presentacion = presentacion_msg
    elif _menciona_presentacion_previa(mensaje_usuario):
        presentacion = ultimo.get("presentacion", "")
    else:
        presentacion = ""
    try:
        respuesta, siguiente_fase, termino, necesidad, ofrecidos, salida = asyncio.run(
            ejecutar_busqueda_producto(mensaje_usuario, contexto, ultimo, presentacion))
    except Exception as e:
        # Turso u otra dependencia caída: se degrada a un mensaje genérico en
        # JSON (200) en lugar de propagar un 500 al cliente.
        logger.error("Producto | falló la búsqueda, se degrada sin catálogo: %s",
                     e, exc_info=True)
        return MENSAJE_CATALOGO_NO_DISPONIBLE, "producto", historial

    if isinstance(salida, dict) and "producto_actual" in salida:
        producto_actual = salida.get("producto_actual")
        recientes = salida.get("ofrecidos_recientes") or ultimo.get("ofrecidos_recientes", [])
        presentacion_estado = salida.get("presentacion", presentacion)
        repregunto = bool(salida.get("repregunto"))
    else:
        producto_actual = salida
        recientes = ultimo.get("ofrecidos_recientes", [])
        presentacion_estado = presentacion
        repregunto = False
    if isinstance(producto_actual, str):
        producto_actual = {"nombre": producto_actual, "slug": ""} if producto_actual else None

    historial_actualizado = list(historial)
    ya_incluye_mensaje = (
        historial_actualizado
        and historial_actualizado[-1].get("role") == "user"
        and historial_actualizado[-1].get("content") == mensaje_usuario
    )
    if not ya_incluye_mensaje:
        historial_actualizado.append({"role": "user", "content": mensaje_usuario})
    historial_actualizado.append({"role": "assistant", "content": respuesta})

    agregando = (bool(session.get(CLAVE_AGREGANDO))
                 if has_request_context() else False)
    if siguiente_fase == "venta" or (agregando and (producto_actual or len(recientes) == 1)):
        item = producto_actual
        if not item and len(recientes) == 1:
            item = recientes[0]
        items = []
        if item:
            items.append({
                "nombre": item.get("nombre"),
                "slug": item.get("slug"),
                "cantidad": 1,
            })
        preparar_venta(items, modo="agregar" if agregando else None)

    if siguiente_fase != "producto":
        historial_actualizado = []
    else:
        # Siempre se guarda un estado: producto elegido o "ninguno".
        historial_actualizado = _guardar_estado(
            historial_actualizado, termino, necesidad, ofrecidos,
            presentacion=presentacion_estado,
            producto_actual=producto_actual,
            ofrecidos_recientes=recientes,
            repregunto=repregunto)

    return respuesta, siguiente_fase, historial_actualizado

async def ejecutar_busqueda_producto(mensaje_usuario: str, contexto: str = "",
                                     ultimo: dict | None = None,
                                     presentacion: str = ""):
    """
    Búsqueda completa de un producto (corrutina).
    Devuelve (respuesta, siguiente_fase, termino, necesidad, ofrecidos, producto_actual),
    donde `producto_actual` es {"nombre", "slug"} o None.
    `ultimo` es el estado interno previo; `presentacion` es la presentación
    pedida en el turno (o la vigente si el cliente dice "esa presentación").
    """
    ultimo = ultimo or {}
    ofrecidos_previos = list(ultimo.get("ofrecidos") or [])
    recientes_previos = _normalizar_recientes(ultimo.get("ofrecidos_recientes"))
    producto_previo = _producto_actual_previo(ultimo)
    vigente_previo = (producto_previo or {}).get("nombre", "")
    termino_previo = vigente_previo or str(ultimo.get("termino") or "")
    presentacion = presentacion or detectar_presentacion(mensaje_usuario)
    inicio = time.perf_counter()
    logger.info("Producto | mensaje=%r | contexto=%r | presentacion=%r",
                recortar(mensaje_usuario), recortar(contexto, 120), presentacion)

    if menciona_producto_bloqueado(mensaje_usuario):
        logger.info("Producto | producto bloqueado solicitado por nombre")
        return ("Ese producto no está disponible", "producto", "", "",
                ofrecidos_previos,
                _salida(None, recientes_previos, presentacion))

    # Small talk con conversación en curso: respuesta breve sin volver a saludar.
    if _es_small_talk(mensaje_usuario) and (contexto or ultimo):
        tema = ultimo.get("necesidad") or vigente_previo
        if tema:
            respuesta = (f"Todo bien, gracias. ¿Seguimos con lo de {tema} "
                         "o quieres que te muestre otra opción?")
        else:
            respuesta = "Todo bien, gracias. ¿Seguimos con lo que estabas viendo?"
        logger.info("Producto | small talk → respuesta breve | tema=%r", recortar(tema or "", 80))
        return respuesta, "producto", str(ultimo.get("termino") or termino_previo), ultimo.get("necesidad", ""), ofrecidos_previos, _salida(producto_previo, recientes_previos, presentacion)

    # Paso 1: Extraer término, necesidad e intención. Si es un seguimiento claro
    # sobre el producto en curso y no menciona otro producto del catálogo, se
    # omite el extractor (LLM) y se usa el estado previo (ahorro de tokens).
    pide_alternativa = _pide_alternativa(mensaje_usuario)
    es_dato = _parece_dato_puntual(mensaje_usuario)
    seguimiento = False
    if ((termino_previo)
            and (_es_seguimiento(mensaje_usuario) or pide_alternativa)
            and not await menciona_producto(mensaje_usuario)):
        seguimiento = True
        datos = {}
        termino = termino_previo
        necesidad = ultimo.get("necesidad", "")
        intencion = "producto"
        requiere_web = es_dato and not pide_alternativa
        logger.info("Producto | seguimiento detectado → extractor omitido | vigente=%r | termino=%r | necesidad=%r | alternativa=%s | requiere_web=%s",
                    recortar(vigente_previo, 80), recortar(termino, 80),
                    recortar(necesidad, 80), pide_alternativa, requiere_web)
    else:
        datos = extraer_termino(mensaje_usuario, contexto,
                                vigente_previo,
                                ultimo.get("necesidad", ""))
        termino = datos["termino"]
        necesidad = datos["necesidad"]
        intencion = datos["intencion"]
        requiere_web = bool(datos["requiere_web"] or es_dato)

    # La presentación, el precio o la disponibilidad NO activan la web: solo
    # dosis, contraindicaciones o modo de uso (detectados localmente).
    if presentacion and not _parece_dato_puntual(mensaje_usuario):
        requiere_web = False

    buscar_alternativas = bool(seguimiento and pide_alternativa and necesidad)

    if datos.get("error_json"):
        logger.warning("Producto | extractor rechaz? JSON ? negativa segura")
        return (MENSAJE_NEGATIVA_SEGURA, "producto", termino, necesidad,
                ofrecidos_previos,
                _salida(None, recientes_previos, presentacion))

    # Regla de negocio: un tratamiento nunca se salta a la fase tratamiento
    # desde producto; primero pasa por el historial clínico.
    if intencion == "tratamiento":
        logger.info("Producto | intencion=tratamiento → derivando a historial clínico")
        logger.info("Producto resuelto | %.0f ms | siguiente=historial | respuesta=%r",
                    (time.perf_counter() - inicio) * 1000, recortar(TRANSICION_HISTORIAL, 200))
        return TRANSICION_HISTORIAL, "historial", "", "", [], _salida(None, recientes_previos, presentacion)

    intencion = _ajustar_intencion(mensaje_usuario, intencion)
    siguiente_fase = "venta" if intencion == "venta" else "producto"

    # Referencias a productos ya ofrecidos ("el gotero", "el de cápsulas",
    # "el primero"): resuelven contra los últimos dos antes de buscar.
    referencia = _resolver_referencia(mensaje_usuario, recientes_previos, vigente_previo)
    if referencia:
        termino = referencia["nombre"]
        logger.info("Producto | referencia resuelta → %r | presentacion=%r",
                    recortar(termino, 80), referencia.get("presentacion") or "-")

    # Fallback: el extractor falló (p. ej. cuota diaria) → reutilizar el último
    # término/necesidad de la conversación en vez de perder el turno.
    if not termino and datos.get("fallo") and termino_previo:
        termino = termino_previo
        necesidad = necesidad or ultimo.get("necesidad", "")
        requiere_web = requiere_web or es_dato
        logger.warning("Producto | extractor falló → reutilizando término=%r | necesidad=%r | requiere_web=%s",
                       recortar(termino, 80), recortar(necesidad, 80), requiere_web)

    producto_objetivo = (referencia or {}).get("nombre") or termino

    # Necesidad vigente: si el extractor no la devolvió y el turno es un
    # seguimiento o pide presentación, se reutiliza la de la conversación.
    termino_vendedor = termino
    if not necesidad and ultimo.get("necesidad") and (presentacion or seguimiento):
        necesidad = ultimo["necesidad"]
        termino_vendedor = termino_vendedor or necesidad

    # Búsqueda: alternativas, términos de `busqueda` o término del extractor.
    # Los términos se consultan en paralelo; si hay presentación pedida, se
    # filtra por nombre y, si no hay stock, se busca una alternativa avisando.
    resultados_db = []
    presentacion_no_disponible = False
    terminos_busqueda = datos.get("busqueda") or []
    resultados_kb = []
    condiciones_kb = []
    busqueda_kb = False
    kb_consultada = False

    # Búsqueda por KB (alias → condición → productos). Se omite en seguimientos
    # de un producto concreto, cambios de presentación y datos puntuales, donde
    # manda el estado de la conversación o la ficha del producto vigente.
    if (comp_kb.KB_BUSQUEDA and not buscar_alternativas and not presentacion
            and not termino and not (referencia or es_dato)):
        kb_consultada = True
        try:
            resultados_kb, condiciones_kb = await comp_kb.buscar_por_kb(
                mensaje_usuario)
        except Exception as e:
            logger.warning("Producto | falló la búsqueda KB (%s) → se usa la ficha", e)
        if condiciones_kb:
            for condicion in condiciones_kb[:3]:
                nombre_condicion = (condicion.get("nombre") or "").strip()
                if nombre_condicion and nombre_condicion not in terminos_busqueda:
                    terminos_busqueda.append(nombre_condicion)
            if not termino and not necesidad:
                termino = condiciones_kb[0]["nombre"]
                necesidad = termino
                termino_vendedor = termino
        if resultados_kb:
            busqueda_kb = True
            resultados_db = resultados_kb
            if not termino:
                termino = (condiciones_kb[0]["nombre"] if condiciones_kb
                           else (necesidad or "producto"))
            termino_vendedor = termino or necesidad
            logger.info("Producto | KB encontró %d producto(s) para %r | condiciones=%s",
                        len(resultados_kb), recortar(mensaje_usuario, 80),
                        [c["nombre"] for c in condiciones_kb[:3]])

    busqueda_otro = False
    if _pide_otro(mensaje_usuario) and len(recientes_previos) <= 1:
        condicion_otro = (ultimo.get("necesidad") or necesidad
                          or ultimo.get("termino") or termino
                          or termino_previo or mensaje_usuario)
        alternativas = await _buscar_otras_opciones(
            condicion_otro, recientes_previos)
        if alternativas:
            resultados_db = alternativas
            termino = condicion_otro
            termino_vendedor = condicion_otro
            busqueda_otro = True
            logger.info("Producto | 'el otro' con un solo ofrecido → %d alternativa(s) de %r",
                        len(alternativas), recortar(condicion_otro, 80))
        else:
            respuesta = ("No tengo otra opción registrada para esa condición. "
                         "¿Quieres que busque algo más?")
            logger.info("Producto | 'el otro' sin alternativas para %r",
                        recortar(condicion_otro, 80))
            return (respuesta, "producto", termino, necesidad,
                    ofrecidos_previos,
                    _salida(None, recientes_previos, presentacion))

    if busqueda_otro:
        pass
    elif busqueda_kb:
        resultados_db = resultados_kb
    elif buscar_alternativas:
        resultados_db, presentacion_no_disponible = await _buscar_alternativas_necesidad(
            necesidad, ofrecidos_previos, presentacion)
        termino_vendedor = necesidad
        if resultados_db:
            logger.info("Producto | alternativa por necesidad=%r presentacion=%r excluyendo %d ofrecido(s) → %d resultado(s)",
                        recortar(necesidad, 80), presentacion or "-", len(ofrecidos_previos), len(resultados_db))
        else:
            logger.info("Producto | sin alternativas nuevas para necesidad=%r", recortar(necesidad, 80))
            respuesta = (f"No encontré más opciones para {necesidad}. "
                         "¿Quieres que busque otra cosa?")
            logger.info("Producto resuelto | %.0f ms | siguiente=producto | respuesta=%r",
                        (time.perf_counter() - inicio) * 1000, recortar(respuesta, 200))
            return respuesta, "producto", termino, necesidad, ofrecidos_previos, _salida(producto_previo, recientes_previos, presentacion)
    elif presentacion and vigente_previo and not termino:
        # Cambio de presentación sobre el vigente. Solo cuando el extractor no
        # devolvió un término explícito: si lo devolvió, ese término manda.
        resultados_vigente = await buscar_producto(vigente_previo, necesidad, presentacion)
        disponibles = [p for p in resultados_vigente if p.get("disponible")]
        if disponibles:
            resultados_db = disponibles
            termino = vigente_previo
            termino_vendedor = vigente_previo
            logger.info("Producto | vigente=%r en presentacion=%r → %d resultado(s)",
                        recortar(vigente_previo, 80), presentacion, len(disponibles))
        else:
            resultados_db, presentacion_no_disponible = await _buscar_alternativas_necesidad(
                necesidad, ofrecidos_previos, presentacion)
            termino = necesidad if resultados_db else ""
            termino_vendedor = necesidad
            logger.info("Producto | vigente=%r sin presentacion=%r → búsqueda por necesidad → %d resultado(s)",
                        recortar(vigente_previo, 80), presentacion, len(resultados_db))
    elif not termino and terminos_busqueda:
        resultados_por_termino = await _buscar_terminos_paralelo(
            terminos_busqueda, necesidad, presentacion)
        for candidato, resultados_candidato in zip(terminos_busqueda, resultados_por_termino):
            logger.info("Producto | sin término → %r encontró %d resultado(s)",
                        recortar(candidato, 80), len(resultados_candidato))
        resultados_db = _consolidar_resultados(resultados_por_termino, terminos_busqueda, necesidad)
        if presentacion and not any(p.get("disponible") for p in resultados_db):
            resultados_sin_presentacion = await _buscar_terminos_paralelo(
                terminos_busqueda, necesidad)
            resultados_db = _con_stock(_consolidar_resultados(
                resultados_sin_presentacion, terminos_busqueda, necesidad))
            presentacion_no_disponible = True
        elif presentacion:
            resultados_db = [p for p in resultados_db if p.get("disponible")]
        if resultados_db:
            termino = necesidad or ", ".join(terminos_busqueda[:2])
            termino_vendedor = termino
            logger.info("Producto | búsqueda por necesidad consolidó %d resultado(s) de %d término(s) | termino_estado=%r",
                        len(resultados_db), len(terminos_busqueda), recortar(termino, 80))
    elif termino:
        resultados_db, presentacion_no_disponible = await _buscar_termino_con_presentacion(
            termino, necesidad, presentacion)
        if resultados_db:
            logger.info("Producto | %d resultado(s) en Turso para %r | presentacion=%r",
                        len(resultados_db), recortar(termino, 80), presentacion or "-")
        else:
            logger.warning("Producto | sin resultados en Turso para %r", termino)

        if presentacion and resultados_db:
            de_presentacion = [p for p in resultados_db
                               if _producto_tiene_presentacion(p, presentacion)]
            if de_presentacion:
                resultados_db = de_presentacion

        # El término explícito manda. Si no existe en la presentación pedida, se
        # busca una alternativa por necesidad; si no hay, se conserva el
        # producto real y el vendedor avisa de la presentación (no se pierde el
        # turno ni se repregunta).
        if (presentacion and presentacion_no_disponible and resultados_db
                and not any(_producto_tiene_presentacion(p, presentacion)
                            for p in resultados_db)):
            alternativas, alt_no_disponible = ([], False)
            if necesidad:
                alternativas, alt_no_disponible = await _buscar_alternativas_necesidad(
                    necesidad, ofrecidos_previos, presentacion)
            if alternativas:
                resultados_db = alternativas
                presentacion_no_disponible = alt_no_disponible
                termino = necesidad
                termino_vendedor = necesidad
                logger.info("Producto | término sin presentación=%r → alternativa por necesidad → %d resultado(s)",
                            presentacion, len(resultados_db))
            else:
                presentacion_no_disponible = True
                logger.info("Producto | término sin presentación=%r y sin alternativa por necesidad → se conserva %r y se avisa",
                            presentacion, recortar(termino, 80))
    elif presentacion and necesidad:
        resultados_db, presentacion_no_disponible = await _buscar_alternativas_necesidad(
            necesidad, ofrecidos_previos, presentacion)
        termino = necesidad if resultados_db else ""
        termino_vendedor = necesidad
        logger.info("Producto | presentación=%r + necesidad=%r → %d resultado(s)",
                    presentacion, recortar(necesidad, 80), len(resultados_db))

    # Búsqueda complementaria por necesidad: sinónimos + descripción y
    # para_que_sirve en español. Si no hay término explícito, las coincidencias
    # por necesidad van primero; si lo hay, se añaden como alternativas.
    if (necesidad and not buscar_alternativas and not busqueda_kb
            and not busqueda_otro):
        resultados_necesidad = await buscar_por_necesidad(
            necesidad, excluir=ofrecidos_previos, presentacion=presentacion)
        if resultados_necesidad:
            if not resultados_db:
                resultados_db = resultados_necesidad
                termino = necesidad
                termino_vendedor = necesidad
            elif terminos_busqueda:
                # Sin término explícito: las coincidencias por necesidad van
                # primero y los términos del extractor se añaden después.
                resultados_db = _unir_resultados(
                    resultados_necesidad, resultados_db)
                termino = necesidad
                termino_vendedor = necesidad
            elif termino and any(
                    _relevancia_producto(p, [termino]) < 3
                    for p in resultados_db):
                resultados_db = _consolidar_resultados(
                    [resultados_db, resultados_necesidad], [termino], necesidad)
            else:
                # Término explícito sin coincidencia real: la necesidad manda.
                resultados_db = _unir_resultados(
                    resultados_necesidad, resultados_db)
                termino = necesidad
                termino_vendedor = necesidad
            logger.info("Producto | necesidad=%r complementó la búsqueda → %d resultado(s)",
                        recortar(necesidad, 80), len(resultados_db))

    # Respaldo por ficha tras la KB: solo quedan productos cuya ficha contenga
    # el término, la necesidad o la condición/alias como frase completa. Una
    # palabra genérica suelta ("piel", "tos", "dolor", "vitamina"...) no basta.
    if kb_consultada and not busqueda_kb:
        frases_ficha = _frases_ficha(termino, necesidad, condiciones_kb,
                                     terminos_busqueda)
        if frases_ficha:
            resultados_db = filtrar_por_ficha(resultados_db, frases_ficha)
            if not resultados_db:
                logger.info("Producto | sin producto relevante en ficha para %r "
                            "(frases=%s) → respuesta honesta",
                            recortar(mensaje_usuario, 80),
                            [recortar(f, 60) for f in frases_ficha[:4]])
                return (MENSAJE_SIN_PRODUCTO_RELEVANTE, "producto",
                        termino or necesidad, necesidad, ofrecidos_previos,
                        _salida(None, recientes_previos, presentacion))

    resultados_db = filtrar_no_bloqueados(resultados_db)

    # Seguridad por edad: filtra productos no aptos antes de mostrarlos.
    edad_mencionada = detectar_edad(mensaje_usuario)
    aviso_edad = ""
    if edad_mencionada is not None:
        if resultados_db:
            aptos, sin_dato, _ = filtrar_productos_por_edad(
                resultados_db, mensaje_usuario)
            if aptos:
                resultados_db = aptos
                if sin_dato:
                    aviso_edad = advertencia_edad(edad_mencionada)
            elif sin_dato:
                resultados_db = sin_dato
                aviso_edad = advertencia_edad(edad_mencionada)
            else:
                logger.info("Producto | sin productos aptos para edad=%s",
                            edad_mencionada)
                return (mensaje_sin_producto_edad(edad_mencionada), "producto",
                        termino or necesidad, necesidad, ofrecidos_previos,
                        _salida(None, recientes_previos, presentacion))
        elif termino or necesidad:
            logger.info("Producto | sin resultados y edad=%s → consulta pediátrica",
                        edad_mencionada)
            return (mensaje_sin_producto_edad(edad_mencionada), "producto",
                    termino or necesidad, necesidad, ofrecidos_previos,
                    _salida(None, recientes_previos, presentacion))

    # Seguridad por dosis: la ficha manda; nunca se inventan números.
    if resultados_db:
        producto_dosis = _producto_para_dosis(
            resultados_db, producto_objetivo or termino)
        if producto_dosis:
            evaluacion = evaluar_dosis(producto_dosis, mensaje_usuario)
            if evaluacion and evaluacion["estado"] in ("excede", "sin_dato"):
                respuesta = respuesta_dosis(producto_dosis, evaluacion)
                if aviso_edad:
                    respuesta = f"{respuesta}\n\n{aviso_edad}"
                logger.info("Producto | dosis rechazada/incierta | estado=%s | producto=%r",
                            evaluacion["estado"],
                            recortar(producto_dosis.get("nombre") or "", 80))
                return (respuesta, "producto", termino or necesidad, necesidad,
                        ofrecidos_previos,
                        _salida(None, recientes_previos, presentacion))

    # Si el cliente preguntó por un producto ya ofrecido (o por un dato de un
    # producto concreto), el vendedor recibe solo ese producto: no debe mezclar
    # el nombre de otro en la misma respuesta.
    if producto_objetivo and (referencia or es_dato) and resultados_db:
        filtrados = _filtrar_por_nombre(resultados_db, producto_objetivo)
        if filtrados:
            resultados_db = filtrados
            logger.info("Producto | respuesta acotada a %r", recortar(producto_objetivo, 80))

    # Pregunta de dato: responder sobre el producto objetivo, no sobre otro
    # que la búsqueda por nombre haya podido devolver.
    objetivo_dato = producto_objetivo or vigente_previo
    if (es_dato and not presentacion and objetivo_dato and resultados_db):
        exacto = [p for p in resultados_db
                  if _normalizar(p.get("nombre") or "") == _normalizar(objetivo_dato)]
        if exacto:
            resultados_db = exacto
            termino = objetivo_dato
            termino_vendedor = objetivo_dato
            logger.info("Producto | dato fijado al objetivo=%r", recortar(objetivo_dato, 80))

    # Sin término (ni búsqueda por necesidad con resultados): repregunta natural
    # generada por el LLM. Si ya se repreguntó una vez en el turno anterior, no
    # se vuelve a preguntar: se ofrece la mejor coincidencia (si la hay) o se
    # dice claramente que no hay una opción en el catálogo.
    if not termino:
        if ultimo.get("repregunto"):
            necesidad_msg = necesidad or ultimo.get("necesidad") or "eso"
            respuesta = (f"No encontré una opción en el catálogo para "
                         f"{necesidad_msg}. ¿Quieres que busque otra cosa?")
            logger.info("Producto | sin término y ya repreguntó → respuesta de cierre")
            return respuesta, "producto", "", necesidad, ofrecidos_previos, _salida(
                None, recientes_previos, presentacion, repregunto=True)
        if datos.get("limite_diario"):
            logger.error("Producto | sin término y cuota diaria agotada → respuesta sin LLM")
            return MENSAJE_SIN_CUOTA, "producto", "", "", ofrecidos_previos, _salida(
                None, recientes_previos, presentacion)
        logger.warning("Producto | sin término (intencion=%s) → repregunta con LLM", intencion)
        respuesta_repregunta = generar_repregunta(mensaje_usuario, contexto, necesidad)
        logger.info("Producto resuelto | %.0f ms | siguiente=producto | respuesta=%r",
                    (time.perf_counter() - inicio) * 1000, recortar(respuesta_repregunta, 200))
        return respuesta_repregunta, "producto", "", "", ofrecidos_previos, _salida(
            None, recientes_previos, presentacion, repregunto=True)

    # Paso 2b: Respaldo web (Tavily) si la DB no alcanza: el cliente pide un
    # dato puntual (requiere_web) o Turso no devolvió nada para el término.
    resultados_web = []
    if TAVILY_API_KEY and (requiere_web or not resultados_db):
        nombre_db = resultados_db[0]["nombre"] if resultados_db else (vigente_previo or "")
        consulta = consulta_web(termino_vendedor, necesidad, mensaje_usuario,
                                incluir_necesidad=not (seguimiento and vigente_previo))
        resultados_web = buscar_en_web(consulta, termino_vendedor, nombre_db)

    # Paso 3: Generar la respuesta conversacional con IA. Si el vendedor no
    # puede usar el LLM (p. ej. cuota diaria agotada), responde un texto
    # determinista con los datos reales: el turno no se pierde y se guarda el
    # estado para el siguiente mensaje.
    contexto_vendedor = "" if (referencia or es_dato) else contexto
    medicos_extra = requiere_campos_medicos(mensaje_usuario)
    try:
        respuesta_final = generar_respuesta_vendedor(mensaje_usuario, termino_vendedor, necesidad,
                                                     resultados_db, contexto_vendedor, resultados_web,
                                                     requiere_web=requiere_web,
                                                     presentacion=presentacion,
                                                     presentacion_no_disponible=presentacion_no_disponible,
                                                     medicos_extra=medicos_extra)
    except Exception as e:
        if es_limite_diario(e):
            logger.error("Producto | cuota diaria agotada en el vendedor → respuesta determinista sin LLM")
        else:
            logger.error("Producto | falló el vendedor (%s) → respuesta determinista sin LLM", e, exc_info=True)
        respuesta_final = _respuesta_sin_llm(termino_vendedor, resultados_db, requiere_web)
        if presentacion and presentacion_no_disponible:
            respuesta_final = f"No tengo {presentacion} para eso con existencias. {respuesta_final}"
    if aviso_edad and aviso_edad not in respuesta_final:
        respuesta_final = f"{respuesta_final}\n\n{aviso_edad}"

    elegido = _producto_elegido(respuesta_final, resultados_db, vigente_previo,
                                es_dato, producto_objetivo)
    producto_actual = _producto_actual_desde(elegido)
    if (producto_actual is None and has_request_context()
            and session.get(CLAVE_AGREGANDO) and len(resultados_db) == 1):
        producto_actual = _producto_actual_desde(resultados_db[0])
    if producto_actual is None and es_dato:
        producto_actual = producto_previo
    recientes = _actualizar_recientes(recientes_previos, producto_actual, presentacion)
    ofrecidos = _acotar_ofrecidos(ofrecidos_previos + [p["nombre"] for p in resultados_db])
    logger.info("Producto resuelto | %.0f ms | termino=%r | termino_vendedor=%r | necesidad=%r | presentacion=%r | producto_actual=%r | siguiente=%s | respuesta=%r",
                (time.perf_counter() - inicio) * 1000, termino, recortar(termino_vendedor, 80),
                recortar(necesidad, 80), presentacion or "-",
                recortar((producto_actual or {}).get("nombre", ""), 80),
                siguiente_fase, recortar(respuesta_final, 200))

    return respuesta_final, siguiente_fase, termino, necesidad, ofrecidos, _salida(producto_actual, recientes, presentacion)

def generar_repregunta(mensaje_usuario: str, contexto: str = "", necesidad: str = "") -> str:
    """
    Genera con el LLM una repregunta natural usando el historial reciente y la
    necesidad ya mencionada. Si el LLM falla, devuelve el mensaje de error.
    """
    logger.info("Producto | repregunta | mensaje=%r | necesidad=%r",
                recortar(mensaje_usuario), recortar(necesidad, 80))
    try:
        respuesta = llamar_groq(
            messages=[
                {"role": "system", "content": PROMPT_REPREGUNTA.format(
                    contexto=contexto or "(sin contexto previo)",
                    necesidad=necesidad or "")},
                {"role": "user", "content": mensaje_usuario},
            ],
            temperature=0.3,
        )
        texto = (respuesta.choices[0].message.content or "").strip()
        if texto:
            logger.info("Producto | repregunta lista=%r", recortar(texto, 200))
            return texto
        logger.warning("Producto | el modelo devolvió repregunta vacía")
    except Exception as e:
        logger.error("Producto | falló la repregunta: %s", e, exc_info=True)
    return "Lo siento, tuve un problema para responder. Intenta de nuevo en unos segundos."
