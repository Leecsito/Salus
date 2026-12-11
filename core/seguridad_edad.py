"""Reglas deterministas de seguridad por edad para todas las fases.

No usa LLM: detecta la edad mencionada por el cliente y compara con
`edad_recomendada` de cada producto. Si el dato no existe o no se entiende,
el producto solo puede mostrarse con una advertencia de consultar al médico.
"""
import re
import unicodedata

_RE_EDAD = re.compile(r"\b(\d{1,2})\s*(?:anos|años)\b")
_RE_TENGO = re.compile(r"\btengo\s+(\d{1,2})\s*(?:,|\.|;|$)")
_RE_MAYORES = re.compile(
    r"(?:mayores?\s+(?:de|a)|a\s+partir\s+de|desde\s+(?:los\s+)?|"
    r"m[aá]s\s+de|solo\s+para\s+mayores?\s+de)\s*(\d{1,3})")
_RE_MENORES = re.compile(r"menores?\s+de\s+(\d{1,3})")
_RE_HASTA = re.compile(r"hasta\s+(?:los\s+)?(\d{1,3})")
_RE_ENTRE = re.compile(
    r"(?:entre|de)\s+(\d{1,3})\s*(?:a|y|-)\s*(\d{1,3})\s*anos?")
_RE_MAS = re.compile(r"(\d{1,3})\s*(?:anos|años)?\s*\+")


def normalizar(texto: str) -> str:
    plano = "".join(
        c for c in unicodedata.normalize("NFKD", (texto or "").lower())
        if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", plano).strip()


def detectar_edad(mensaje: str) -> int | None:
    """Edad mencionada (0-120) o None. Ignora duraciones ('hace 3 años')."""
    plano = normalizar(mensaje)
    if not plano:
        return None
    for coincidencia in _RE_EDAD.finditer(plano):
        antes = plano[max(0, coincidencia.start() - 20):coincidencia.start()]
        if "hace" in antes:
            continue
        edad = int(coincidencia.group(1))
        if 0 <= edad <= 120:
            return edad
    for coincidencia in _RE_TENGO.finditer(plano):
        edad = int(coincidencia.group(1))
        if 0 <= edad <= 120:
            return edad
    if re.search(r"\bbebe\b|\bbebé\b", plano):
        return 1
    if "adolescente" in plano:
        return 13
    if re.search(r"\bnino\b|\bniño\b|\bnina\b|\bniña\b|\bhijo\b|\bhija\b", plano):
        return 10
    return None


def es_menor(edad: int | None) -> bool:
    return edad is not None and edad < 18


def _rango(texto: str) -> tuple[int | None, int | None]:
    """Extrae (mínimo, máximo) de una frase de edad recomendada."""
    minimo = maximo = None
    if not texto:
        return None, None
    if "todas las edades" in texto or "cualquier edad" in texto:
        return 0, 120
    match = _RE_MAYORES.search(texto)
    if match:
        minimo = int(match.group(1))
    elif re.search(r"\badultos?\b", texto):
        minimo = 18
    match = _RE_MAS.search(texto)
    if match and minimo is None:
        minimo = int(match.group(1))
    match = _RE_ENTRE.search(texto)
    if match:
        minimo, maximo = int(match.group(1)), int(match.group(2))
    match = _RE_HASTA.search(texto)
    if match and maximo is None:
        maximo = int(match.group(1))
    match = _RE_MENORES.search(texto)
    if match:
        numero = int(match.group(1))
        contexto = texto[max(0, match.start() - 35):match.start()]
        if re.search(r"\b(?:no\s+(?:apto|recomendad[oa]|usar|consumir|tomar)|"
                     r"contraindicad[oa])\b", contexto):
            if minimo is None:
                minimo = numero
        elif maximo is None:
            maximo = numero
    if re.search(r"\bninos?\b|\binfantil\b|\bpediatric[oa]\b", texto):
        if maximo is None and minimo is None:
            maximo = 12
    if minimo is not None and maximo is not None and minimo > maximo:
        maximo = None
    return minimo, maximo


def evaluar_edad_producto(producto: dict, edad: int | None) -> str:
    """Devuelve 'apto', 'no_apto' o 'sin_dato'."""
    if edad is None:
        return "sin_dato"
    original = str(producto.get("edad_recomendada") or "").strip()
    texto = normalizar(original)
    if not texto:
        return "sin_dato"
    minimo, maximo = _rango(texto)
    if minimo is None and maximo is None:
        return "sin_dato"
    if minimo is not None and edad < minimo:
        return "no_apto"
    if maximo is not None and edad > maximo:
        return "no_apto"
    return "apto"


def filtrar_productos_por_edad(productos: list, mensaje: str):
    """Devuelve (aptos, sin_dato, hubo_no_aptos) para la edad del mensaje."""
    edad = detectar_edad(mensaje)
    if edad is None:
        return list(productos or []), [], False
    aptos, sin_dato = [], []
    hubo_no = False
    for producto in productos or []:
        estado = evaluar_edad_producto(producto, edad)
        if estado == "apto":
            aptos.append(producto)
        elif estado == "sin_dato":
            sin_dato.append(producto)
        else:
            hubo_no = True
    return aptos, sin_dato, hubo_no


def mensaje_sin_producto_edad(edad: int | None) -> str:
    if es_menor(edad):
        return ("Para un niño o adolescente de esa edad no tenemos un producto "
                "apto. Te recomiendo consultar al pediatra antes de usar "
                "cualquier suplemento.")
    return ("Para esa edad no tenemos un producto apto. Te recomiendo "
            "consultar al médico antes de usar cualquier suplemento.")


def advertencia_edad(edad: int | None) -> str:
    if es_menor(edad):
        return ("La ficha no especifica una edad mínima clara. Consulta al "
                "pediatra antes de dárselo a un menor.")
    return ""
