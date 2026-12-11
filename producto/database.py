"""
database.py — Consulta a la base de datos Turso.
Responsabilidad: conectarse a Turso (SQLite serverless) y buscar productos
por nombre o descripción. Devuelve una lista de diccionarios con los datos.

Ranking del chat: (1) relevancia (coincidencia en el nombre > marca >
descripción), (2) coincidencia de la necesidad del cliente en
`para_que_sirve`/`descripcion`, (3) stock > 0 primero y (4) desempate estable
por nombre. Los campos de la tienda web (foto_url, video_url, info_completada,
categoria_id, star/superstar) NO participan en el orden del chat.
La búsqueda ignora acentos ('vitamagnésio' encuentra 'VITAMAGNESIO PLUS') y
espacios raros de la DB (\u202f, \xa0): el término se normaliza y las columnas
se comparan con REPLACE en SQL.
Si no hay coincidencias exactas, hay un reintento tolerante a erratas leves
(p. ej. 'vitamagensio' → 'VITAMAGNESIO PLUS') por prefijo + similitud.
El stock NO influye en el orden. Los productos ocultos (oculto = 1) TAMBIÉN
se consultan: el chat debe poder recomendarlos aunque no se muestren en la
tienda (decisión de negocio; el catálogo web mantiene su propia visibilidad).
"""
import difflib
import logging
import re
import unicodedata
import libsql_client

# Importa las credenciales y parámetros desde el módulo central de configuración (core)
from core.config import (TURSO_URL, TURSO_TOKEN, LIMITE_PRODUCTOS,
                         MODO_PRUEBA, PRUEBA_PRODUCTOS_IDS)
from core.logs import recortar
from core.necesidades import expandir_necesidad
from core.seguridad_producto import filtrar_no_bloqueados

logger = logging.getLogger("salus.turso")

_ACENTOS = (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u"), ("ü", "u"), ("ñ", "n"),
            ("Á", "A"), ("É", "E"), ("Í", "I"), ("Ó", "O"), ("Ú", "U"), ("Ü", "U"), ("Ñ", "N"))

def _sin_acentos(texto: str) -> str:
    """Minúsculas, sin diacríticos y con espacios simples (la DB usa \u202f y \xa0)."""
    plano = "".join(c for c in unicodedata.normalize("NFKD", texto)
                    if not unicodedata.combining(c)).lower()
    return re.sub(r"\s+", " ", plano.replace("\u202f", " ").replace("\xa0", " ")).strip()

def _columna_sin_acentos(columna: str) -> str:
    """
    Expresión SQL que quita tildes/ñ y unifica espacios raros de la DB (\u202f,
    \xa0), igual que `_sin_acentos` hace con el término (Turso no trae unaccent).
    """
    expr = columna
    for acentuada, plana in _ACENTOS:
        expr = f"REPLACE({expr}, '{acentuada}', '{plana}')"
    return f"REPLACE(REPLACE({expr}, '\u202f', ' '), '\xa0', ' ')"

_NOMBRE_N = _columna_sin_acentos("nombre_producto")
_DESCRIPCION_N = _columna_sin_acentos("descripcion")
_MARCA_N = _columna_sin_acentos("marca")
_PARA_QUE_SIRVE_N = _columna_sin_acentos("para_que_sirve")
_COMO_TOMAR_N = _columna_sin_acentos("como_tomar")

# Presentaciones que el chat reconoce en `nombre_producto`.
_PRESENTACIONES_SQL = {
    "cápsulas": ("%capsula%", "%capsulas%", "%caps%"),
    "tabletas": ("%tableta%", "%tabletas%", "%comprimido%", "%comprimidos%"),
    "gotas": ("%gota%", "%gotas%", "%gotero%"),
    "jarabe": ("%jarabe%",),
    "polvo": ("%polvo%",),
    "sobres": ("%sobre%", "%sobres%", "%sachet%"),
    "softgels": ("%softgel%", "%softgels%", "%sofgel%", "%soft gel%"),
    "crema": ("%crema%", "%pomada%", "%unguento%"),
    "aceite": ("%aceite%",),
}

def _filtro_presentacion(presentacion: str) -> tuple[str, list]:
    """Devuelve el fragmento SQL y sus parámetros para filtrar por presentación."""
    patrones = _PRESENTACIONES_SQL.get(presentacion, ())
    condiciones = [f"{_NOMBRE_N} LIKE ?" for _ in patrones]
    parametros = list(patrones)
    # Ansiolife y otros goteros no llevan "Gotas" en el nombre: se reconoce por
    # el modo de uso ("gotas", "gotero", "pipeta").
    if presentacion == "gotas":
        for patron in ("%gota%", "%gotero%", "%pipeta%"):
            condiciones.append(f"{_COMO_TOMAR_N} LIKE ?")
            parametros.append(patron)
    if presentacion == "aceite":
        # Los nombres pueden estar en inglés (Cod Liver Oil): la descripción
        # española confirma la presentación aceite.
        condiciones.append(f"{_DESCRIPCION_N} LIKE ?")
        parametros.append("%aceite%")
    if not condiciones:
        return "", []
    return " AND (" + " OR ".join(condiciones) + ")", parametros


def _marcadores(cantidad: int) -> str:
    return ", ".join("?" for _ in range(cantidad))


def _filtro_modo_prueba() -> tuple[str, list]:
    """Fragmento SQL y parámetros que limitan el catálogo al MODO_PRUEBA."""
    if not MODO_PRUEBA or not PRUEBA_PRODUCTOS_IDS:
        return "", []
    return (f" AND p.id IN ({_marcadores(len(PRUEBA_PRODUCTOS_IDS))})",
            list(PRUEBA_PRODUCTOS_IDS))


# Similitud mínima (difflib) para aceptar un candidato del reintento por erratas,
# y filas que se piden a Turso para puntuar ese reintento.
UMBRAL_APROXIMADO = 0.85
_CANDIDATOS_LIMITE = 50

# Muletillas que no cuentan como palabras clave en la segunda pasada de búsqueda.
_STOPWORDS = {"de", "del", "la", "las", "el", "los", "un", "una", "unos", "unas",
              "para", "con", "sin", "por", "y", "o", "al", "en", "mas", "más"}

_COLUMNAS = """nombre_producto, marca, descripcion, precio1, slug,
       para_que_sirve, como_tomar, dosis, via_administracion,
       edad_recomendada, contraindicaciones, advertencias, recomendaciones,
       (stock > 0) AS disponible"""

# Orden del chat: relevancia (nombre > marca > descripción), coincidencia de la
# necesidad en la ficha, stock > 0 y desempate estable por nombre. Los campos
# de la tienda (foto, video, info_completada, categoría, star) NO participan.
_SQL_RELEVANCIA = f"""CASE
        WHEN {_NOMBRE_N} LIKE ? THEN 0
        WHEN {_MARCA_N} LIKE ? THEN 1
        ELSE 2
    END"""

# `estrés oxidativo` no es una coincidencia válida para una necesidad emocional
# ("estrés"): se excluye de la coincidencia específica y queda al final.
_SQL_NECESIDAD = f"""CASE
        WHEN {_PARA_QUE_SIRVE_N} LIKE ? AND {_PARA_QUE_SIRVE_N} NOT LIKE ? THEN 0
        WHEN {_DESCRIPCION_N} LIKE ? AND {_DESCRIPCION_N} NOT LIKE ? THEN 1
        ELSE 2
    END"""

_SQL_STOCK = "CASE WHEN stock > 0 THEN 0 ELSE 1 END"

def _patron_penalizacion(necesidad_normalizada: str) -> str:
    """Patrón que se excluye de la coincidencia de necesidad (estrés oxidativo)."""
    if "estres" in necesidad_normalizada:
        return "%estres oxidativo%"
    return "%__salus_sin_penalizacion__%"

def _patron_necesidad(necesidad_normalizada: str) -> str:
    """Patrón LIKE de la necesidad; si no hay, usa un valor que no coincide."""
    return f"%{necesidad_normalizada}%" if necesidad_normalizada else "%__salus_sin_necesidad__%"

def _sql_busqueda(filtro_presentacion: str = "", filtro_prueba: str = "") -> str:
    return f"""
SELECT {_COLUMNAS}
FROM productos AS p
WHERE ({_NOMBRE_N} LIKE ? OR {_DESCRIPCION_N} LIKE ? OR {_PARA_QUE_SIRVE_N} LIKE ? OR {_MARCA_N} LIKE ?){filtro_presentacion}{filtro_prueba}
ORDER BY
    {_SQL_RELEVANCIA},
    {_SQL_NECESIDAD},
    {_SQL_STOCK},
    {_NOMBRE_N} ASC
LIMIT ?
"""

CONSULTA_SQL = _sql_busqueda(filtro_prueba=_filtro_modo_prueba()[0])

def _sql_candidatos(filtro_presentacion: str = "", filtro_prueba: str = "") -> str:
    return f"""
SELECT {_COLUMNAS}
FROM productos AS p
WHERE ({_NOMBRE_N} LIKE ? OR {_MARCA_N} LIKE ?){filtro_presentacion}{filtro_prueba}
ORDER BY
    CASE
        WHEN {_NOMBRE_N} LIKE ? THEN 0
        WHEN {_MARCA_N} LIKE ? THEN 1
        ELSE 2
    END,
    {_SQL_NECESIDAD},
    {_SQL_STOCK},
    {_NOMBRE_N} ASC
LIMIT ?
"""

CONSULTA_CANDIDATOS_SQL = _sql_candidatos(filtro_prueba=_filtro_modo_prueba()[0])

def _fila_a_dict(fila) -> dict:
    """Convierte una fila de Turso al contrato de dict del proyecto."""
    slug = fila[4]
    return {
        "nombre":            fila[0],
        "marca":             fila[1],
        "descripcion":       fila[2],
        "precio":            f"${fila[3]:.2f}" if isinstance(fila[3], (int, float)) else fila[3],
        "enlace":            f"https://www.naturesgreenec.com/producto/{slug}" if slug else None,
        "para_que_sirve":    fila[5],
        "como_tomar":        fila[6],
        "dosis":             fila[7],
        "via_administracion":fila[8],
        "edad_recomendada":  fila[9],
        "contraindicaciones":fila[10],
        "advertencias":      fila[11],
        "recomendaciones":   fila[12],
        "disponible":        bool(fila[13]),
    }

async def _consultar(sql: str, parametros: list) -> list:
    """Ejecuta una consulta contra Turso y devuelve las filas ya normalizadas."""
    async with libsql_client.create_client(url=TURSO_URL, auth_token=TURSO_TOKEN) as db:
        resultado = await db.execute(sql, parametros)
        return [_fila_a_dict(fila) for fila in resultado.rows]

async def _consultar_crudo(sql: str, parametros: list) -> list:
    """Ejecuta una consulta contra Turso y devuelve las filas sin normalizar."""
    async with libsql_client.create_client(url=TURSO_URL, auth_token=TURSO_TOKEN) as db:
        resultado = await db.execute(sql, parametros)
        return resultado.rows

async def buscar_producto(termino: str, necesidad: str = "", presentacion: str = "") -> list:
    """
    Consulta Turso con el término dado (hasta LIMITE_PRODUCTOS filas, las más
    relevantes). Si no hay coincidencias exactas, reintenta tolerando erratas
    leves del término. `necesidad` afina el orden y `presentacion` filtra por
    nombre (cápsulas, tabletas, gotas, jarabe, polvo, sobres, softgels, crema,
    aceite). Devuelve lista de dicts o [].
    """
    termino_normalizado = _sin_acentos(termino)
    necesidad_normalizada = _sin_acentos(necesidad)
    termino_sql = f"%{termino_normalizado}%"
    necesidad_sql = _patron_necesidad(necesidad_normalizada)
    penalizacion_sql = _patron_penalizacion(necesidad_normalizada)
    filtro, parametros_presentacion = _filtro_presentacion(presentacion)
    filtro_prueba, parametros_prueba = _filtro_modo_prueba()
    sql = _sql_busqueda(filtro, filtro_prueba)
    logger.info("Turso → consulta productos LIKE %r (normalizado, sin acentos) | necesidad=%r | presentacion=%r | limite=%d | ranking=relevancia+necesidad+stock+nombre",
                recortar(termino_normalizado, 80), recortar(necesidad_normalizada, 80),
                presentacion or "-", LIMITE_PRODUCTOS)
    productos = await _consultar(sql, [termino_sql, termino_sql, termino_sql,
                                       termino_sql]
                                      + parametros_presentacion
                                      + parametros_prueba
                                      + [termino_sql, termino_sql,
                                         necesidad_sql, penalizacion_sql,
                                         necesidad_sql, penalizacion_sql,
                                         LIMITE_PRODUCTOS])

    # Segunda pasada por palabras clave: "glicinato de magnesio" también debe
    # traer "Magnesio Glicinato 600 mg" (mismas palabras en otro orden).
    palabras = _palabras_clave(termino_normalizado)
    if len(palabras) >= 2 and len(productos) < LIMITE_PRODUCTOS:
        extra = await _buscar_por_palabras(palabras, excluir={p["nombre"] for p in productos},
                                           necesidad=necesidad_normalizada,
                                           presentacion=presentacion)
        if extra:
            logger.info("Turso | búsqueda por palabras añadió %d fila(s) para %r",
                        len(extra), recortar(termino_normalizado, 80))
            productos.extend(extra[:LIMITE_PRODUCTOS - len(productos)])

    if not productos:
        productos = await _buscar_aproximado(termino_normalizado, necesidad_normalizada,
                                              presentacion)
    logger.info("Turso ← %d fila(s)", len(productos))
    productos = filtrar_no_bloqueados(productos)
    return productos

async def buscar_por_necesidad(necesidad: str, excluir: list | None = None,
                               presentacion: str = "") -> list:
    """
    Busca productos por la necesidad del cliente en `para_que_sirve` y
    `descripcion` (normalizados sin tildes), expandiendo la necesidad con el
    diccionario general de sinónimos de `core.necesidades`. Prioridad:
    1) término original en el nombre; 2) frase original completa en
    `para_que_sirve`/`descripcion`; 3) sinónimos (solo para completar);
    4) stock y nombre. Las frases de varias palabras se buscan como frase.
    """
    necesidad_n = _sin_acentos(necesidad)
    if not necesidad_n:
        return []
    variantes = [v for v in expandir_necesidad(necesidad_n) if v]
    if necesidad_n not in variantes:
        variantes.insert(0, necesidad_n)
    sinonimos = [v for v in variantes if v != necesidad_n]
    condiciones = " OR ".join(
        f"({_PARA_QUE_SIRVE_N} LIKE ? OR {_DESCRIPCION_N} LIKE ?)"
        for _ in variantes)
    parametros = []
    for variante in variantes:
        parametros += [f"%{variante}%", f"%{variante}%"]
    filtro, parametros_presentacion = _filtro_presentacion(presentacion)
    filtro_prueba, parametros_prueba = _filtro_modo_prueba()
    excluidos = {(n or "").strip().lower() for n in (excluir or []) if n}
    sql = f"""
    SELECT {_COLUMNAS}
    FROM productos AS p
    WHERE ({condiciones}){filtro}{filtro_prueba}
    ORDER BY
        {_SQL_STOCK},
        stock DESC,
        {_NOMBRE_N} ASC
    LIMIT ?
    """
    filas = await _consultar(
        sql, parametros + parametros_presentacion + parametros_prueba
        + [LIMITE_PRODUCTOS * 10])

    def _frase_en(texto: str, frase: str) -> bool:
        """Coincidencia de la frase completa; palabras cortas con límite."""
        texto = _sin_acentos(texto or "")
        if necesidad_n == "estres":
            texto = texto.replace("estres oxidativo", "")
        if not frase:
            return False
        if len(frase.split()) > 1:
            return frase in texto
        if len(frase) <= 4:
            return re.search(rf"\b{re.escape(frase)}\b", texto) is not None
        return frase in texto

    def _clave(producto: dict):
        nombre = _sin_acentos(producto.get("nombre") or "")
        para = _sin_acentos(producto.get("para_que_sirve") or "")
        descripcion = _sin_acentos(producto.get("descripcion") or "")
        # 1. Término original en el nombre del producto.
        if _frase_en(nombre, necesidad_n):
            return (0, 0, 0, 0, not bool(producto.get("disponible")), nombre)
        # 2. Frase original completa en para_que_sirve o descripción.
        if _frase_en(para, necesidad_n):
            return (1, 0, 0, 0, not bool(producto.get("disponible")), nombre)
        if _frase_en(descripcion, necesidad_n):
            return (1, 1, 0, 0, not bool(producto.get("disponible")), nombre)
        # 3. Sinónimos expandidos: solo completan, nunca superan a 1 o 2.
        sinonimos_para = sum(1 for v in sinonimos if _frase_en(para, v))
        sinonimos_desc = sum(1 for v in sinonimos if _frase_en(descripcion, v))
        if sinonimos_para or sinonimos_desc:
            return (2, 0 if sinonimos_para else 1, -sinonimos_para,
                    -sinonimos_desc, not bool(producto.get("disponible")), nombre)
        return (3, 0, 0, 0, not bool(producto.get("disponible")), nombre)

    filtrados = []
    for producto in filas:
        if (producto.get("nombre") or "").strip().lower() in excluidos:
            continue
        clave = _clave(producto)
        if clave[0] < 3:  # solo coincidencias de frase/sinónimo, no subcadenas
            filtrados.append((clave, producto))
    logger.info("Turso | necesidad=%r expandida a %s | %d fila(s)",
                recortar(necesidad_n, 80), variantes[:6], len(filtrados))
    filtrados.sort(key=lambda par: par[0])
    return filtrar_no_bloqueados([producto for _, producto in filtrados][:LIMITE_PRODUCTOS])

# Palabras que por sí solas no identifican un producto: aparecen en muchas
# fichas y no justifican una recomendación. El respaldo por ficha exige la
# frase completa (término, condición o alias), no una coincidencia suelta.
_FRASES_GENERICAS = {
    "piel", "pieles", "tos", "dolor", "dolores", "vitamina", "vitaminas",
    "fiebre", "inflamacion", "hinchazon", "picazon", "comezon",
    "malestar", "molestia", "molestias", "sintoma", "sintomas",
    "salud", "bienestar", "natural", "producto", "productos",
    "suplemento", "suplementos", "alimento", "alimentos", "comida",
    "comidas", "cuerpo", "organismo",
}


def es_frase_generica(frase: str) -> bool:
    """True si la frase es una palabra genérica sin valor de búsqueda."""
    return _sin_acentos(frase) in _FRASES_GENERICAS


def ficha_contiene_frase(producto: dict, frase: str) -> bool:
    """True si nombre, para_que_sirve o descripción contienen la frase completa."""
    frase_n = _sin_acentos(frase)
    if not frase_n or es_frase_generica(frase_n):
        return False
    patron = rf"(?<![a-z0-9]){re.escape(frase_n)}(?![a-z0-9])"
    for campo in ("nombre", "para_que_sirve", "descripcion"):
        if re.search(patron, _sin_acentos(producto.get(campo) or "")):
            return True
    return False


def filtrar_por_ficha(resultados: list, frases: list) -> list:
    """
    Deja solo productos cuya ficha contenga alguna frase relevante completa.

    `frases` son el término, la necesidad y los nombres/alias de la condición
    pedida. Las palabras genéricas ("piel", "tos", "dolor", "vitamina"...) se
    ignoran: no alcanzan para recomendar un producto por sí solas.
    """
    limpias = []
    for frase in frases or []:
        frase_n = _sin_acentos(str(frase or "")).strip()
        if frase_n and not es_frase_generica(frase_n) and frase_n not in limpias:
            limpias.append(frase_n)
    if not limpias:
        return []
    return [p for p in resultados or []
            if any(ficha_contiene_frase(p, frase) for frase in limpias)]


def _relevancia_producto(producto: dict, terminos: list) -> int:
    """0 = nombre, 1 = marca, 2 = descripción, 3 = sin coincidencia."""
    nombre = _sin_acentos(producto.get("nombre") or "")
    marca = _sin_acentos(producto.get("marca") or "")
    descripcion = _sin_acentos(producto.get("descripcion") or "")
    for termino in terminos:
        termino_n = _sin_acentos(termino)
        if not termino_n:
            continue
        if termino_n in nombre:
            return 0
        if termino_n in marca:
            return 1
        if termino_n in descripcion:
            return 2
    return 3

def _coincidencia_necesidad(producto: dict, necesidad_normalizada: str) -> int:
    """0 = para_que_sirve, 1 = descripción, 2 = sin coincidencia."""
    if not necesidad_normalizada:
        return 2
    para = _sin_acentos(producto.get("para_que_sirve") or "")
    descripcion = _sin_acentos(producto.get("descripcion") or "")
    penaliza = "estres oxidativo" in para or "estres oxidativo" in descripcion
    if necesidad_normalizada == "estres" and penaliza:
        return 2
    if necesidad_normalizada in para:
        return 0
    if necesidad_normalizada in descripcion:
        return 1
    return 2

def ordenar_resultados(resultados: list, terminos: list, necesidad: str = "") -> list:
    """
    Ordena en Python los resultados consolidados de varios términos de `busqueda`:
    relevancia (nombre > marca > descripción), coincidencia de necesidad,
    stock > 0 y nombre. No usa los campos de la tienda web.
    """
    necesidad_n = _sin_acentos(necesidad)
    return sorted(
        resultados,
        key=lambda p: (
            _relevancia_producto(p, terminos),
            _coincidencia_necesidad(p, necesidad_n),
            not bool(p.get("disponible")),
            _sin_acentos(p.get("nombre") or ""),
        ),
    )

def _palabras_clave(termino_normalizado: str) -> list:
    """Palabras significativas (>= 3 letras, sin muletillas) del término."""
    return [p for p in re.split(r"\W+", termino_normalizado)
            if len(p) >= 3 and p not in _STOPWORDS]

# Palabras de pregunta/conversación que no pueden ser nombre o marca de producto.
_PALABRAS_IGNORADAS = _STOPWORDS | {
    "como", "hora", "toma", "tomar", "tomarlo", "tomo", "dosis", "cada", "cuanto",
    "cuantas", "sirve", "recomienda", "recomiendas", "recomiendan", "diferencia",
    "precio", "cuesta", "puedo", "debo", "antes", "despues", "efervescente",
    "contraindicaciones", "advertencias", "efectos", "secundarios", "modo", "uso",
    "solo", "tienen", "hay", "mas", "esta", "estan", "cual", "cuales", "mejor",
    "bueno", "otro", "mismo", "disponible", "stock", "manana", "noche", "dia",
    "capsulas", "tabletas", "sobres", "sachets", "unidades", "envase", "frasco",
    "cuando", "donde", "quien", "algo", "algun", "alguna", "tengo", "quiero",
    "necesito", "busco", "venden", "disponen", "gracias", "hola", "buenas", "favor",
    "puede", "sabe", "saben", "dormir", "tomarse", "tomas", "dias", "veces",
}

def _candidatos_producto(mensaje: str) -> list:
    """Palabras del mensaje que podrían ser nombre o marca de producto."""
    plano = _sin_acentos(mensaje)
    return [p for p in re.split(r"\W+", plano)
            if len(p) >= 4 and p not in _PALABRAS_IGNORADAS]

async def menciona_producto(mensaje: str) -> bool:
    """
    Chequeo local contra Turso (sin LLM): True si alguna palabra del mensaje
    coincide con el nombre o la marca de un producto visible. Permite decidir si
    un seguimiento puede resolverse con el estado previo (ahorro de tokens).
    Ante error de DB devuelve True (conservador: se usará el extractor).
    """
    palabras = _candidatos_producto(mensaje)
    if not palabras:
        return False
    condiciones = " OR ".join(f"({_NOMBRE_N} LIKE ? OR {_MARCA_N} LIKE ?)" for _ in palabras)
    parametros = []
    for palabra in palabras:
        parametros += [f"%{palabra}%", f"%{palabra}%"]
    filtro_prueba, parametros_prueba = _filtro_modo_prueba()
    sql = f"SELECT 1 FROM productos AS p WHERE ({condiciones}){filtro_prueba} LIMIT 1"
    try:
        filas = await _consultar_crudo(sql, parametros + parametros_prueba)
        return bool(filas)
    except Exception as e:
        logger.warning("Turso | falló el chequeo de mención (%s) → se usará el extractor", e)
        return True

async def _buscar_por_palabras(palabras: list, excluir: set, necesidad: str = "",
                               presentacion: str = "") -> list:
    """
    Exige TODAS las palabras clave en nombre o marca (no en descripción, para
    no diluir con productos que solo las mencionan). Ordena por necesidad,
    stock y nombre. Devuelve las filas nuevas.
    """
    condiciones = " AND ".join(f"({_NOMBRE_N} LIKE ? OR {_MARCA_N} LIKE ?)" for _ in palabras)
    parametros = []
    for palabra in palabras:
        parametros += [f"%{palabra}%", f"%{palabra}%"]
    necesidad_sql = _patron_necesidad(necesidad)
    penalizacion_sql = _patron_penalizacion(necesidad)
    filtro, parametros_presentacion = _filtro_presentacion(presentacion)
    filtro_prueba, parametros_prueba = _filtro_modo_prueba()
    sql = (f"SELECT {_COLUMNAS} FROM productos AS p WHERE {condiciones}{filtro}{filtro_prueba} "
           f"ORDER BY {_SQL_NECESIDAD}, {_SQL_STOCK}, {_NOMBRE_N} ASC LIMIT ?")
    filas = await _consultar(sql, parametros + parametros_presentacion
                                  + parametros_prueba
                                  + [necesidad_sql, penalizacion_sql,
                                     necesidad_sql, penalizacion_sql,
                                     LIMITE_PRODUCTOS + len(excluir)])
    return filtrar_no_bloqueados([fila for fila in filas if fila["nombre"] not in excluir])

async def _buscar_aproximado(termino_normalizado: str, necesidad: str = "",
                             presentacion: str = "") -> list:
    """
    Reintento por erratas: busca candidatos por el prefijo de la palabra más
    larga del término y conserva los que se parecen al término completo
    (similitud difflib >= UMBRAL_APROXIMADO). Evita falsos positivos.
    """
    palabras = [p for p in re.split(r"\W+", termino_normalizado) if len(p) >= 5]
    if not palabras:
        return []
    prefijo = max(palabras, key=len)[:5]
    necesidad_sql = _patron_necesidad(necesidad)
    penalizacion_sql = _patron_penalizacion(necesidad)
    filtro, parametros_presentacion = _filtro_presentacion(presentacion)
    filtro_prueba, parametros_prueba = _filtro_modo_prueba()
    sql = _sql_candidatos(filtro, filtro_prueba)
    logger.info("Turso | sin coincidencias exactas para %r → reintento aproximado por prefijo %r",
                recortar(termino_normalizado, 80), prefijo + "%")
    candidatos = await _consultar(sql, [f"%{prefijo}%", f"%{prefijo}%"]
                                       + parametros_presentacion
                                       + parametros_prueba
                                       + [f"%{prefijo}%", f"%{prefijo}%",
                                          necesidad_sql, penalizacion_sql,
                                          necesidad_sql, penalizacion_sql,
                                          _CANDIDATOS_LIMITE])

    def similitud(producto: dict) -> float:
        nombre = _sin_acentos(producto.get("nombre") or "")
        marca = _sin_acentos(producto.get("marca") or "")
        return max(difflib.SequenceMatcher(None, termino_normalizado, nombre).ratio(),
                   difflib.SequenceMatcher(None, termino_normalizado, marca).ratio())

    aproximados = [p for p in sorted(candidatos, key=similitud, reverse=True)
                   if similitud(p) >= UMBRAL_APROXIMADO][:LIMITE_PRODUCTOS]
    logger.info("Turso | aproximado: %d candidato(s), %d sobre el umbral %.2f",
                len(candidatos), len(aproximados), UMBRAL_APROXIMADO)
    return filtrar_no_bloqueados(aproximados)
