"""
seguridad.py — Filtro de seguridad determinista para la fase de tratamiento.

Evalúa cada producto de `tratamiento_productos` contra los datos clínicos de
`session['historial_clinico']`:

- edad frente a `productos.edad_recomendada`
- embarazo/lactancia, enfermedades, medicamentos y alergias frente a
  `productos.contraindicaciones` y `productos.advertencias`

El filtro está SIEMPRE activo (no depende de FILTRAR_DISPONIBILIDAD). No usa
LLM ni escribe en Turso. Devuelve motivos de descarte y advertencias; el
orquestador decide qué mostrar.

Criterio conservador:
- `contraindicaciones` + una condición del historial => descarte.
- `advertencias` + una condición del historial => advertencia, salvo que la
  propia advertencia use una prohibición explícita ("no usar", "evitar"…).
- La edad fuera del rango indicado => descarte.
"""
import re
import unicodedata

# Palabras que no identifican una condición, medicamento o alergia concreta.
_STOP_ENFERMEDADES = {
    "tengo", "padezco", "sufro", "enfermedad", "enfermedades", "diagnosticada",
    "diagnosticado", "cronica", "cronico", "leve", "moderada", "moderado",
    "grave", "tipo", "grado", "problema", "problemas", "salud", "actualmente",
    "tambien", "solo", "pero", "ninguna", "ninguno", "nada", "indicado",
    "indico", "aplica", "desde", "hace", "años", "anos", "meses", "dias",
}

_STOP_MEDICAMENTOS = {
    "tomo", "tomando", "medicamento", "medicamentos", "pastilla", "pastillas",
    "suplemento", "suplementos", "cada", "dia", "dias", "dosis", "ninguno",
    "ninguna", "nada", "actualmente", "tambien", "solo", "pero", "una", "unos",
    "unas", "para", "contra", "desde", "hace", "años", "anos", "meses",
}

_STOP_ALERGIAS = {
    "alergia", "alergias", "alergico", "alergica", "tengo", "soy", "ninguna",
    "ninguno", "nada", "medicamentos", "medicamento", "alimentos", "alimento",
    "plantas", "planta", "pero", "tambien", "solo", "desde", "hace",
}

# Condiciones frecuentes con sus variantes en las fichas de producto.
_SINONIMOS_CONDICION = {
    "higado": ("higado", "hepatico", "hepatica", "hepaticos", "hepaticas",
               "hepatitis"),
    "rinon": ("rinon", "renal", "renales"),
    "corazon": ("corazon", "cardiaco", "cardiaca", "cardiacos", "cardiacas",
                "cardiovascular", "cardiovasculares"),
    "hipertension": ("hipertension", "hipertenso", "hipertensa", "hipertensos",
                     "hipertensas", "presion alta"),
    "diabetes": ("diabetes", "diabetico", "diabetica", "diabeticos",
                 "diabeticas", "glucosa", "azucar"),
    "tiroides": ("tiroides", "tiroideo", "tiroidea", "tiroideos", "tiroideas",
                 "hipertiroidismo", "hipotiroidismo"),
    "estomago": ("estomago", "gastrico", "gastrica", "gastricos", "gastricas",
                 "gastritis", "ulcera", "ulceras"),
    "intestino": ("intestino", "intestinal", "intestinales", "crohn", "colitis"),
    "asma": ("asma", "asmatico", "asmatica", "asmaticos", "asmaticas",
             "bronquial", "bronquiales"),
    "epilepsia": ("epilepsia", "epileptico", "epileptica", "convulsiones",
                  "convulsion"),
    "cancer": ("cancer", "oncologico", "oncologica", "oncologicos",
               "oncologicas", "tumor", "tumores"),
    "depresion": ("depresion", "depresivo", "depresiva", "depresivos",
                  "depresivas"),
    "ansiedad": ("ansiedad", "ansioso", "ansiosa", "ansiosos", "ansiosas"),
}

# Clases de medicamentos y nombres frecuentes. Permite que "warfarina" choque
# con una advertencia que solo diga "anticoagulantes".
_CLASES_MEDICAMENTOS = {
    "anticoagulante": (
        "anticoagulante", "anticoagulantes", "warfarina", "acenocumarol",
        "heparina", "rivaroxaban", "apixaban", "dabigatran",
    ),
    "antiagregante": ("antiagregante", "antiagregantes", "aspirina", "clopidogrel"),
    "antihipertensivo": (
        "antihipertensivo", "antihipertensivos", "losartan", "enalapril",
        "amlodipino", "hidroclorotiazida", "captopril", "valsartan", "ramipril",
    ),
    "diabetes": (
        "antidiabetico", "antidiabeticos", "metformina", "insulina",
        "glibenclamida", "gliclazida", "sitagliptina",
    ),
    "antidepresivo": (
        "antidepresivo", "antidepresivos", "sertralina", "fluoxetina",
        "escitalopram", "paroxetina", "amitriptilina",
    ),
    "ansiolitico": (
        "ansiolitico", "ansioliticos", "alprazolam", "clonazepam",
        "lorazepam", "diazepam",
    ),
    "tiroides": ("levotiroxina", "eutirox", "tiroides"),
    "inmunosupresor": (
        "inmunosupresor", "inmunosupresores", "ciclosporina", "tacrolimus",
        "metotrexato",
    ),
    "antiepileptico": (
        "antiepileptico", "antiepilepticos", "fenitoina", "carbamazepina",
        "valproato", "lamotrigina",
    ),
    "aine": ("aines", "ibuprofeno", "naproxeno", "diclofenaco", "aspirina"),
}

_TERMINOS_EMBARAZO = (
    "embarazo", "embarazada", "embarazadas", "lactancia", "lactando",
    "amamantando", "gestacion", "gestante",
)
_CUE_HARD = (
    "no usar", "no se recomienda", "no recomendado", "no recomendada",
    "no consumir", "no tomar", "no apto", "contraindicado", "contraindicada",
    "evitar", "abstenerse",
)
_CUE_SOFT = (
    "consultar", "consultar al medico", "precaucion", "supervision",
    "bajo control", "informar", "advertir", "cuidado",
)
_CUE_ALERGIA = ("alergia", "alergico", "alergica", "hipersensibilidad")

_SINTOMAS_GRAVEDAD = (
    "dolor en el pecho", "dolor de pecho", "opresion en el pecho",
    "dificultad para respirar", "dificultad al respirar", "falta de aire",
    "no puedo respirar", "sangrado", "sangre en", "vomito con sangre",
    "vomitos con sangre", "heces negras", "perdida de conciencia", "desmayo",
    "convulsion", "convulsiones", "fiebre alta", "dolor abdominal intenso",
    "rigidez de nuca", "dolor de cabeza subito", "dolor de cabeza intenso",
    "debilidad en un lado", "dificultad para hablar", "vision doble",
    "confusion", "hinchazon de garganta", "dificultad para tragar",
)


def normalizar(texto: str) -> str:
    """Minúsculas, sin tildes/ñ, sin puntuación y con espacios simples."""
    plano = "".join(
        c for c in unicodedata.normalize("NFKD", str(texto or ""))
        if not unicodedata.combining(c)
    ).lower()
    plano = re.sub(r"[^a-z0-9]+", " ", plano)
    return re.sub(r"\s+", " ", plano).strip()


def _clausulas(texto: str) -> list[str]:
    return [normalizar(c) for c in re.split(r"[.;\n]+", str(texto or "")) if c.strip()]


def _tokens(texto: str, stopwords: set) -> set:
    return {
        t for t in normalizar(texto).split()
        if len(t) >= 4 and t not in stopwords and not t.isdigit()
    }


def _contiene_frase(texto: str, frase: str) -> bool:
    if not frase:
        return False
    return f" {frase} " in f" {texto} "


def _contiene_alguna(texto: str, terminos) -> str | None:
    for termino in terminos:
        if termino and _contiene_frase(texto, termino):
            return termino
    return None


def _cue(texto: str, cues) -> bool:
    return any(_contiene_frase(texto, cue) for cue in cues)


def _deduplicar(valores: list[str]) -> list[str]:
    vistos = set()
    salida = []
    for valor in valores:
        if valor and valor not in vistos:
            salida.append(valor)
            vistos.add(valor)
    return salida


# ── Edad ─────────────────────────────────────────────────────────────────────

def _rango_edad(texto: str) -> tuple[int | None, int | None]:
    """Extrae (mínimo, máximo) de una frase de edad recomendada."""
    minimo = None
    maximo = None

    match = re.search(
        r"(?:mayores?\s+(?:de|a)|a\s+partir\s+de|desde\s+(?:los\s+)?|"
        r"m[aá]s\s+de|solo\s+para\s+mayores?\s+de)\s*(\d{1,3})", texto)
    if match:
        minimo = int(match.group(1))
    elif re.search(r"\badultos?\b", texto):
        minimo = 18

    match = re.search(r"(\d{1,3})\s*(?:años|anos)?\s*\+", texto)
    if match and minimo is None:
        minimo = int(match.group(1))

    match = re.search(r"(\d{1,3})\s*(?:años|anos)\s+en\s+adelante", texto)
    if match and minimo is None:
        minimo = int(match.group(1))

    match = re.search(r"hasta\s+(?:los\s+)?(\d{1,3})", texto)
    if match:
        maximo = int(match.group(1))

    for match in re.finditer(r"menores?\s+de\s+(\d{1,3})", texto):
        contexto = texto[max(0, match.start() - 45):match.start()]
        numero = int(match.group(1))
        if re.search(
                r"\b(?:no\s+(?:apto|recomendad[oa]|usar|consumir|tomar)|"
                r"contraindicad[oa])\b", contexto):
            if minimo is None:
                minimo = numero
        elif maximo is None:
            maximo = numero

    match = re.search(
        r"(?:entre|de)\s+(\d{1,3})\s*(?:a|y|-)\s*(\d{1,3})\s*anos?", texto)
    if match:
        minimo = int(match.group(1))
        maximo = int(match.group(2))

    if minimo is not None and maximo is not None and minimo > maximo:
        maximo = None
    return minimo, maximo


def _evaluar_edad(producto: dict, datos: dict) -> list[str]:
    edad = datos.get("edad")
    if not isinstance(edad, int) or edad <= 0:
        return []
    original = str(producto.get("edad_recomendada", ""))
    texto = normalizar(original)
    if not texto:
        return []
    minimo, maximo = _rango_edad(texto)
    # El "+" se pierde al normalizar ("18+" -> "18"): se lee del texto original.
    if minimo is None:
        match = re.search(r"(\d{1,3})\s*(?:años|anos)?\s*\+", original, re.I)
        if match:
            minimo = int(match.group(1))
    if minimo is not None and edad < minimo:
        return [f"Indicado para mayores de {minimo} años; en tu caso no corresponde."]
    if maximo is not None and edad > maximo:
        return [f"Indicado hasta los {maximo} años; en tu caso no corresponde."]
    return []


# ── Embarazo y lactancia ─────────────────────────────────────────────────────

def _esta_embarazada_o_lactando(datos: dict) -> bool:
    estado = normalizar(datos.get("embarazo_lactancia", ""))
    if not estado:
        return False
    if estado in ("si", "sí") or estado.startswith("si "):
        return True
    if "embaraz" in estado or "lactan" in estado or "amamant" in estado:
        return "no " not in f" {estado} " and not estado.startswith("no")
    return False


def _evaluar_embarazo(producto: dict, datos: dict) -> tuple[list[str], list[str]]:
    if not _esta_embarazada_o_lactando(datos):
        return [], []
    motivos, advertencias = [], []
    for campo in ("contraindicaciones", "advertencias"):
        for clausula in _clausulas(producto.get(campo, "")):
            termino = _contiene_alguna(clausula, _TERMINOS_EMBARAZO)
            if not termino:
                continue
            if _cue(clausula, _CUE_HARD):
                motivos.append("El producto no se recomienda durante el embarazo o la lactancia.")
            else:
                advertencias.append(
                    "Menciona embarazo o lactancia: consulta con tu profesional de salud antes de usarlo.")
    return _deduplicar(motivos), _deduplicar(advertencias)


# ── Enfermedades ─────────────────────────────────────────────────────────────

def _sinonimos_condicion(token: str) -> tuple:
    if token in _SINONIMOS_CONDICION:
        return _SINONIMOS_CONDICION[token]
    for variantes in _SINONIMOS_CONDICION.values():
        if token in variantes:
            return variantes
    return (token,)


def _evaluar_enfermedades(producto: dict, datos: dict) -> tuple[list[str], list[str]]:
    tokens = _tokens(datos.get("enfermedades", ""), _STOP_ENFERMEDADES)
    if not tokens:
        return [], []
    motivos, advertencias = [], []
    for campo in ("contraindicaciones", "advertencias"):
        for clausula in _clausulas(producto.get(campo, "")):
            for token in tokens:
                termino = _contiene_alguna(clausula, _sinonimos_condicion(token))
                if not termino:
                    continue
                if campo == "contraindicaciones" or _cue(clausula, _CUE_HARD):
                    motivos.append(
                        "El producto está contraindicado para una condición de tu historial.")
                else:
                    advertencias.append(
                        "El producto menciona una condición de tu historial: consulta con tu profesional de salud.")
                break
    return _deduplicar(motivos), _deduplicar(advertencias)


# ── Medicamentos ─────────────────────────────────────────────────────────────

def _terminos_medicamento(token: str) -> tuple:
    terminos = [token]
    for clase, miembros in _CLASES_MEDICAMENTOS.items():
        if token == clase or token in miembros:
            terminos.extend(miembros)
            terminos.append(clase)
    return tuple(dict.fromkeys(terminos))


def _evaluar_medicamentos(producto: dict, datos: dict) -> tuple[list[str], list[str]]:
    tokens = _tokens(datos.get("medicamentos", ""), _STOP_MEDICAMENTOS)
    if not tokens:
        return [], []
    motivos, advertencias = [], []
    for campo in ("contraindicaciones", "advertencias"):
        for clausula in _clausulas(producto.get(campo, "")):
            for token in tokens:
                termino = _contiene_alguna(clausula, _terminos_medicamento(token))
                if not termino:
                    continue
                if campo == "contraindicaciones" or _cue(clausula, _CUE_HARD):
                    motivos.append(
                        "El producto advierte una interacción con un medicamento de tu historial.")
                else:
                    advertencias.append(
                        "El producto menciona medicamentos: consulta con tu profesional de salud.")
                break

    # Advertencia genérica de interacción si hay medicamentos y la ficha lo pide.
    texto = normalizar(" ".join(
        str(producto.get(campo, "")) for campo in ("contraindicaciones", "advertencias")))
    if (not motivos and _contiene_alguna(
            texto, ("tratamiento farmacologico", "medicamentos", "farmacos"))
            and _cue(texto, _CUE_SOFT)):
        advertencias.append(
            "El producto pide consultar si estás bajo tratamiento farmacológico.")
    return _deduplicar(motivos), _deduplicar(advertencias)


# ── Alergias ─────────────────────────────────────────────────────────────────

def _evaluar_alergias(producto: dict, datos: dict) -> tuple[list[str], list[str]]:
    tokens = _tokens(datos.get("alergias", ""), _STOP_ALERGIAS)
    if not tokens:
        return [], []
    motivos, advertencias = [], []
    for campo in ("contraindicaciones", "advertencias"):
        for clausula in _clausulas(producto.get(campo, "")):
            if _contiene_alguna(clausula, tokens):
                motivos.append(
                    "El producto contiene o advierte un ingrediente relacionado con tus alergias.")
            elif _cue(clausula, _CUE_ALERGIA):
                advertencias.append(
                    "El producto advierte hipersensibilidad o alergia a sus componentes.")
    return _deduplicar(motivos), _deduplicar(advertencias)


# ── API pública ──────────────────────────────────────────────────────────────

def evaluar_producto(producto: dict, datos: dict) -> dict:
    """
    Evalúa un producto contra el historial clínico.
    Devuelve {"permitido": bool, "motivos": [...], "advertencias": [...]}.
    """
    motivos = []
    advertencias = []

    motivos.extend(_evaluar_edad(producto, datos))

    for funcion in (_evaluar_embarazo, _evaluar_enfermedades,
                    _evaluar_medicamentos, _evaluar_alergias):
        encontrados, avisos = funcion(producto, datos)
        motivos.extend(encontrados)
        advertencias.extend(avisos)

    motivos = _deduplicar(motivos)
    advertencias = _deduplicar(advertencias)
    return {
        "permitido": not motivos,
        "motivos": motivos,
        "advertencias": advertencias,
    }


def hay_senales_gravedad(datos: dict) -> list[str]:
    """Devuelve las señales de alarma encontradas en los síntomas del historial."""
    partes = []
    for sintoma in datos.get("sintomas") or []:
        if isinstance(sintoma, dict):
            partes.append(str(sintoma.get("nombre", "")))
        else:
            partes.append(str(sintoma))
    partes.append(str(datos.get("sintomas_texto", "")))
    texto = normalizar(" ".join(partes))
    return [senal for senal in _SINTOMAS_GRAVEDAD if _contiene_frase(texto, senal)]
