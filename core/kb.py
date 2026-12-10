"""
kb.py - Normalización y coincidencia de frases contra la KB de condiciones.

La KB guarda condiciones (enfermedad, síntoma, estado u objetivo), sus alias y
los productos relacionados. Este módulo solo contiene lógica pura: recibe las
filas de alias y decide qué condiciones menciona un mensaje. Así se puede
probar sin Turso y reutilizar tanto en atención como en producto.

Reglas generales:
- Normaliza minúsculas, quita tildes/diacríticos y signos, y unifica espacios.
- Primero busca la frase completa del alias; luego la frase sin relleno
  conversacional; luego exige que estén todos los tokens del alias.
- Los alias de una sola palabra deben tener al menos 4 caracteres y no ser
  muletillas para evitar coincidencias accidentales.
"""
import re
import unicodedata

# Palabras que no aportan a la condición (artículos, verbos de relleno y
# fórmulas típicas de una consulta: "algo para", "tengo", "me duele"...).
_VACIAS = {
    "algo", "algun", "alguna", "algunos", "algunas", "para", "de", "del",
    "la", "el", "los", "las", "un", "una", "unos", "unas", "con", "sin",
    "por", "y", "o", "al", "en", "que", "como", "cual", "cuales", "mas",
    "me", "mi", "mis", "te", "tu", "tus", "se", "su", "sus", "le", "les",
    "tengo", "tienes", "tiene", "tenemos", "estoy", "estas", "esta",
    "estamos", "ando", "andas", "sufro", "sufre", "siento", "sientes",
    "quiero", "quieres", "necesito", "necesitas", "busco", "buscas",
    "dame", "quisiera", "sirve", "sirva", "sirven", "recomiendas",
    "recomienda", "recomiendan", "recomiendame", "problema", "problemas",
    "molestia", "molestias", "dolor", "dolores", "ayuda", "ayudar",
    "producto", "productos", "cosa", "cosas", "favor", "porfavor",
}

# Relleno que se retira del inicio (y de forma repetida) para comparar la
# frase del cliente contra alias más cortos.
_RELLENO = (
    "algo para", "algo que sirva para", "algo que sirve para",
    "que tienen para", "que hay para", "tienen algo para",
    "necesito algo para", "busco algo para", "me recomiendan para",
    "me recomiendas para", "recomiendame algo para", "quisiera algo para",
    "problemas de", "problema de", "molestias de", "molestia de",
    "sufro de", "sufro", "me duele", "me duelen", "me arde", "me arden",
    "tengo", "estoy", "ando", "siento", "quiero", "necesito", "busco",
)

# Alias de una sola palabra o descriptores demasiado generales que nunca
# deben disparar una condición: formarían parte de muchas fichas sin ser el uso.
_GENERICOS = {
    "salud", "bienestar", "cuidado", "natural", "organismo", "cuerpo",
    "funcion", "funcionamiento", "normal", "diario", "equilibrado",
    "equilibrada", "rutina", "vida", "estilo", "apoyo", "sistema",
    "dolor", "dolores", "fiebre", "inflamacion", "hinchazon", "picazon",
    "enrojecimiento", "ruborizacion", "sudoracion", "nauseas", "vomitos",
    "mareo", "escalofrios", "malestar", "molestia", "sensacion", "area",
    "parte", "afectado", "afectada", "intenso", "intensa", "leve",
    "moderado", "moderada", "severo", "severa", "agudo", "aguda",
    "cronico", "cronica", "alta", "alto", "baja", "bajo", "mal", "ardor",
}


def _alias_especifico(alias_norm: str) -> bool:
    """True si el alias conserva algún término con contenido propio."""
    return bool(tokens_contenido(alias_norm))


def tokens_contenido(texto: str) -> list[str]:
    """Tokens con contenido propio (sin muletillas ni descriptores genéricos)."""
    return [p for p in normalizar(texto).split()
            if p not in _VACIAS and p not in _GENERICOS and len(p) >= 3]



def normalizar(texto: str) -> str:
    """Minúsculas, sin tildes/ñ y sin signos; espacios simples."""
    plano = "".join(
        c for c in unicodedata.normalize("NFKD", str(texto or "").lower())
        if not unicodedata.combining(c)
    )
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", plano)).strip()


def _tokens(texto: str) -> list[str]:
    """Tokens significativos (sin muletillas) de un texto normalizado."""
    return [p for p in normalizar(texto).split()
            if len(p) >= 2 and p not in _VACIAS]


def quitar_relleno(texto: str) -> str:
    """
    Quita fórmulas conversacionales y muletillas para quedarse con el núcleo
    de la consulta ("algo para la gastritis" -> "gastritis").
    """
    plano = normalizar(texto)
    cambio = True
    while cambio:
        cambio = False
        for frase in _RELLENO:
            if plano.startswith(frase + " "):
                plano = plano[len(frase) + 1:].strip()
                cambio = True
                break
    # "para el/la", "de/ del" y artículos intercalados no cambian la condición.
    plano = re.sub(r"\b(?:para|de|del|la|el|los|las|un|una|unos|unas)\b", " ", plano)
    return re.sub(r"\s+", " ", plano).strip()


def _frase_en(texto_norm: str, frase_norm: str) -> bool:
    """True si la frase aparece como palabra/frase completa en el texto."""
    if not frase_norm:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(frase_norm)}(?![a-z0-9])",
                     texto_norm) is not None


def puntuar_alias(mensaje: str, alias: str):
    """
    Puntúa la coincidencia de un alias con el mensaje.

    Menor es mejor:
      0 = frase completa en el mensaje original normalizado.
      1 = frase completa tras quitar relleno.
      2 = todos los tokens del alias están en el mensaje (alias de 2+ tokens).
      3 = alias de una sola palabra presente como token.
    Devuelve None si no hay coincidencia suficiente.
    """
    mensaje_n = normalizar(mensaje)
    alias_n = normalizar(alias)
    if not mensaje_n or not alias_n:
        return None
    if len(alias_n) < 3 or not _alias_especifico(alias_n):
        return None
    if _frase_en(mensaje_n, alias_n):
        return (0, -len(alias_n.split()), -len(alias_n))
    limpio = quitar_relleno(mensaje)
    if limpio and _frase_en(limpio, alias_n):
        return (1, -len(alias_n.split()), -len(alias_n))

    tokens_alias = _tokens(alias_n)
    if not tokens_alias:
        return None
    tokens_mensaje = set(_tokens(mensaje_n))
    if len(tokens_alias) >= 2 and all(t in tokens_mensaje for t in tokens_alias):
        return (2, -len(tokens_alias), -len(alias_n))
    if (len(tokens_alias) == 1 and len(tokens_alias[0]) >= 3
            and tokens_alias[0] in tokens_mensaje
            and tokens_alias[0] not in _GENERICOS):
        return (3, -1, -len(alias_n))
    return None


def elegir_condiciones(mensaje: str, filas: list[dict], limite: int = 6) -> list[dict]:
    """
    Elige las condiciones que menciona el mensaje.

    `filas` debe traer dicts con condicion_id, nombre, tipo, nombre_norm y
    alias_norm (una fila por alias). Devuelve como máximo `limite` condiciones,
    ordenadas por calidad de coincidencia y nombre.
    """
    mejores: dict[int, dict] = {}
    for fila in filas:
        try:
            condicion_id = int(fila["condicion_id"])
        except (KeyError, TypeError, ValueError):
            continue
        puntaje = puntuar_alias(mensaje, fila.get("alias_norm") or "")
        if puntaje is None:
            continue
        candidato = {
            "condicion_id": condicion_id,
            "nombre": fila.get("nombre") or "",
            "tipo": fila.get("tipo") or "",
            "nombre_norm": fila.get("nombre_norm") or "",
            "alias_norm": fila.get("alias_norm") or "",
            "puntaje": puntaje,
        }
        anterior = mejores.get(condicion_id)
        if anterior is None or puntaje < anterior["puntaje"]:
            mejores[condicion_id] = candidato

    ordenadas = sorted(
        mejores.values(),
        key=lambda c: (c["puntaje"], c["nombre_norm"], c["condicion_id"]),
    )
    # Si hay una coincidencia de frase completa, no se mezclan condiciones que
    # solo coinciden por una palabra suelta: "me arde el estómago" debe mandar
    # a acidez/ardor, no a cualquier condición que contenga "estómago".
    if ordenadas and ordenadas[0]["puntaje"][0] <= 1:
        ordenadas = [c for c in ordenadas if c["puntaje"][0] <= 1]
    return ordenadas[:max(0, int(limite))]


def pide_tratamiento(mensaje: str) -> bool:
    """True si el cliente pide explícitamente un tratamiento, plan o protocolo."""
    plano = normalizar(mensaje)
    if any(frase in plano for frase in (
            "no quiero tratamiento", "no necesito tratamiento", "sin tratamiento",
            "no quiero plan", "no quiero protocolo")):
        return False
    return any(re.search(rf"\b{re.escape(palabra)}\b", plano)
               for palabra in ("tratamiento", "plan", "protocolo"))


def filtrar_condiciones_especiales(mensaje: str, condiciones: list[dict]) -> list[dict]:
    """Aplica exclusiones generales de tos productiva e infección urinaria."""
    plano = normalizar(mensaje)
    tos_productiva = any(palabra in plano for palabra in (
        "expectorante", "flema", "mucosidad", "tos productiva"))
    urinario = any(palabra in plano for palabra in (
        "infeccion urinaria", "infeccion de vias urinarias",
        "tracto urinario", "vias urinarias"))
    resultado = []
    for condicion in condiciones:
        norm = condicion.get("nombre_norm") or ""
        if tos_productiva and norm == "tos seca":
            continue
        if urinario and "infeccion" in norm and norm != "infeccion del tracto urinario itu":
            continue
        resultado.append(condicion)
    return resultado
