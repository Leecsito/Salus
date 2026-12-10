# Extracto técnico de implementación — SALUS

**Proyecto:** SALUS — chatbot de atención, asesoría y venta para Nature's Green.
**Tipo de aplicación:** Flask + IA conversacional multi-fase + Turso (SQLite serverless).
**Fecha del extracto:** 8 de diciembre de 2026.
**Alcance:** este repositorio corresponde a SALUS (Python/Flask), no a la tienda ni al panel PHP/JS. Por eso el capítulo se concentra en la ruta `/api/chat`, el orquestador de fases, el cliente Groq, la búsqueda en Turso, el filtro clínico, la confirmación transaccional del pedido, el rate limiting y los prompts del asistente.

> **Nota de seguridad:** no se incluye el contenido de `.env`, tokens, API keys, contraseñas ni URLs con credenciales. Los nombres de las variables de entorno se citan solo como identificadores; sus valores no aparecen en este documento. Tampoco se reproducen configuraciones privadas de despliegue.

---

## 1. Árbol de carpetas

Se muestran hasta tres niveles. Se excluyen `venv/`, `__pycache__/`, `.git/`, cachés y archivos multimedia. Se omite `.env` por contener secretos; su plantilla pública es `.env.example`.

```text
SALUS/
├── app.py
├── flujo.py
├── migracion_cie10.py
├── enrich_products.py
├── enrich_log.txt
├── Procfile
├── requirements.txt
├── .env.example
├── .gitignore
├── DOCUMENTACION.md
├── core/
│   ├── __init__.py
│   ├── config.py
│   ├── groq_cliente.py
│   ├── logs.py
│   ├── necesidades.py
│   └── sesion.py
├── saludo/
│   ├── __init__.py
│   └── saludo.py
├── atencion/
│   ├── __init__.py
│   └── atencion.py
├── asesoria/
│   ├── __init__.py
│   └── asesoria.py
├── producto/
│   ├── __init__.py
│   ├── producto.py
│   ├── contexto.py
│   ├── extractor.py
│   ├── database.py
│   ├── vendedor.py
│   └── buscador.py
├── historial/
│   ├── __init__.py
│   ├── historial.py
│   └── sintomas.py
├── tratamiento/
│   ├── __init__.py
│   ├── tratamiento.py
│   ├── database.py
│   └── seguridad.py
├── venta/
│   ├── __init__.py
│   ├── venta.py
│   ├── preparacion.py
│   ├── precios.py
│   ├── database.py
│   └── whatsapp.py
├── templates/
│   └── index.html
├── static/
│   ├── style.css
│   └── script.js
└── tests/
    ├── test_atencion_asesoria.py
    ├── test_casos_plan.py
    ├── test_catalogo_real.py
    ├── test_historial.py
    ├── test_latencia.py
    ├── test_manual_secuencia.py
    ├── test_migracion_cie10.py
    ├── test_normalizacion.py
    ├── test_presentacion.py
    ├── test_ranking.py
    ├── test_repregunta.py
    ├── test_requiere_web.py
    ├── test_seguimientos.py
    ├── test_sesion_compacta.py
    ├── test_small_talk.py
    ├── test_tratamiento.py
    ├── test_vendedor.py
    ├── test_vendedor_breve.py
    ├── test_venta.py
    └── test_vigente.py
```

---

## 2. Tecnologías y versiones exactas

Las versiones del backend están fijadas en `requirements.txt`:

```text
ddgs==9.16.0
Flask==3.1.3
Flask-Limiter==4.1.1
gunicorn==26.2.0
groq==1.7.0
httpx==0.28.1
libsql-client==0.3.1
python-dotenv==1.2.3
```

| Componente | Versión / especificación | Observación |
|---|---|---|
| Python | 3.12.10 en el entorno local verificado | `requirements.txt` no fija la versión de Python; la documentación del proyecto declara Python 3.11 como entorno objetivo. |
| Flask | 3.1.3 | Rutas HTTP, sesiones firmadas y renderizado de plantillas. |
| Flask-Limiter | 4.1.1 | Límite de peticiones por IP en `/api/chat`. |
| Gunicorn | 26.2.0 | Servidor WSGI de producción. |
| Groq SDK | 1.7.0 | Cliente de los modelos `openai/gpt-oss-20b` y `openai/gpt-oss-120b`. |
| libsql-client | 0.3.1 | Acceso a Turso (SQLite serverless). |
| python-dotenv | 1.2.3 | Carga de variables de entorno en desarrollo local. |
| httpx | 0.28.1 | Cliente HTTP para la búsqueda web de respaldo (Tavily). |
| ddgs | 9.16.0 | Respaldo gratuito de búsqueda web en el ETL `enrich_products.py` (DuckDuckGo). |
| Frontend | HTML5 + CSS3 + JavaScript vanilla | No existe `package.json`; no hay framework JS ni build step. |
| Base de datos | Turso / SQLite serverless | Catálogo, enfermedades, tratamientos y checkout. |
| Modelo de diálogo | `openai/gpt-oss-20b` (`GROQ_MODEL`) | Saludo, atención, asesoría, vendedor y repregunta. |
| Modelo de extracción | `openai/gpt-oss-120b` (`GROQ_MODEL_EXTRACCION`) | Extracción de término, necesidad, intención y `requiere_web`. |

No existen `package.json` ni `composer.json`: el proyecto no usa Node.js ni PHP.

---

## 3. Fragmentos de código clave

### 3.1 Ruta `/api/chat` — `app.py`

La ruta se presenta en dos fragmentos contiguos para respetar el límite de 40 líneas por fragmento.

**Archivo:** `app.py` (líneas 83–98).
**Qué hace:** declara la ruta `POST /api/chat`, aplica el límite de 30 peticiones por minuto y 500 por día, y valida que el cuerpo sea un JSON con un mensaje no vacío.

```python
@app.route("/api/chat", methods=["POST"])
@limiter.limit("30 per minute;500 per day")
def chat():
    """
    Endpoint del chat: valida la petición, delega en el orquestador (flujo.py)
    y persiste la fase/historial resultantes en la sesión.
    """
    data = request.get_json(force=True, silent=True)
    if not data:
        logger.warning("Solicitud rechazada: sin JSON válido")
        return jsonify({"respuesta": "Solicitud inválida. Envía un JSON con el campo 'mensaje'."}), 400

    mensaje_usuario = data.get("mensaje", "").strip()
    if not mensaje_usuario:
        logger.warning("Solicitud rechazada: mensaje vacío")
        return jsonify({"respuesta": "El mensaje no puede estar vacío."}), 400
```

**Archivo:** `app.py` (líneas 100–136).
**Qué hace:** recupera o reinicia la sesión, lee la fase y el historial compacto, despacha el mensaje a `flujo.despachar()`, persiste la nueva fase y el historial, y devuelve siempre un JSON. Los logs omiten el contenido de las fases clínicas y del pedido.

```python
    # Sesión nueva o de una versión anterior: se reinicia a la fase inicial
    if not _sesion_valida():
        _iniciar_sesion()

    fase_actual = session.get('fase', flujo.FASE_INICIAL)
    historial = compactar_historial(session.get('historial', []))

    inicio = time.perf_counter()
    # Historial, tratamiento y venta pueden contener datos de salud o del
    # pedido: no se registran en logs (el buffer es accesible por /api/logs
    # y la LOPDP exige minimizar).
    fases_privadas = ("historial", "tratamiento", "venta")
    if fase_actual in fases_privadas:
        logger.info("→ POST /api/chat | fase=%s | mensaje=<omitido por privacidad>", fase_actual)
    else:
        logger.info("→ POST /api/chat | fase=%s | mensaje=%r",
                    fase_actual, recortar(mensaje_usuario))

    def ok(respuesta, fase):
        if fase in fases_privadas or fase_actual in fases_privadas:
            logger.info("← POST /api/chat | fase=%s | %.0f ms | respuesta=<omitida por privacidad>",
                        fase, (time.perf_counter() - inicio) * 1000)
        else:
            logger.info("← POST /api/chat | fase=%s | %.0f ms | respuesta=%r",
                        fase, (time.perf_counter() - inicio) * 1000, recortar(respuesta, 200))
        return jsonify({"respuesta": respuesta, "fase": fase})

    try:
        respuesta, nueva_fase, nuevo_historial = flujo.despachar(fase_actual, mensaje_usuario, historial)
        session['fase'] = nueva_fase
        session['historial'] = compactar_historial(nuevo_historial)
        session.modified = True
        return ok(respuesta, nueva_fase)

    except Exception as e:
        logger.error("Error procesando mensaje: %s", e, exc_info=True)
        return jsonify({"respuesta": "Lo siento, ocurrió un error al procesar tu mensaje. Intenta de nuevo."}), 500
```

### 3.2 Orquestador central y guarda de tratamiento — `flujo.py`

**Archivo:** `flujo.py` (líneas 48–75).
**Qué hace:** despacha el mensaje al componente de la fase actual y aplica la guarda estructural: solo se puede entrar a `tratamiento` desde `historial` y con el intake clínico validado. Permanecer en `tratamiento` sí está permitido.

```python
def despachar(fase: str, mensaje: str, historial: list):
    """
    Envía el mensaje al componente de la fase actual.
    Devuelve (respuesta, siguiente_fase, historial).
    Si la fase no existe, reinicia la conversación en FASE_INICIAL.
    Guarda central: si un componente intenta ENTRAR a "tratamiento" desde una
    fase que no es "historial", la transición se bloquea y se redirige al
    historial clínico. Permanecer en "tratamiento" (siguiente_fase igual a la
    fase actual) sí está permitido.
    """
    responder = FASES.get(fase)
    if responder is None:
        logger.warning("Fase desconocida %r → reiniciando a %s", fase, FASE_INICIAL)
        return "Sesión reiniciada. ¿En qué te puedo ayudar?", FASE_INICIAL, []

    respuesta, siguiente_fase, historial_actualizado = responder(mensaje, historial)

    if siguiente_fase == "tratamiento" and fase != "tratamiento":
        if fase not in ORIGENES_PERMITIDOS_A_TRATAMIENTO:
            logger.warning("Transición a tratamiento bloqueada desde %r → historial clínico", fase)
            return TRANSICION_A_HISTORIAL, "historial", []
        # Defensa estructural: aunque el origen sea historial, el intake debe
        # estar validado en la sesión (síntomas, edad y medicamentos).
        if not comp_historial.intake_validado():
            logger.warning("Transición a tratamiento bloqueada: intake clínico incompleto")
            return TRANSICION_INTAKE_INCOMPLETO, "historial", []

    return respuesta, siguiente_fase, historial_actualizado
```

### 3.3 Cliente Groq con rotación de API keys — `core/groq_cliente.py`

**Archivo:** `core/groq_cliente.py` (líneas 31–64).
**Qué hace:** crea el cliente Groq con `max_retries=0` y recorre las API keys disponibles. Ante HTTP 401 o 429 salta a la siguiente key tras una pausa breve; si todas fallan, relanza la excepción. La key se registra enmascarada.

```python
def llamar_groq(messages, model=MODELO, temperature=0.3, response_format=None):
    """
    Llama a la API de Groq con fallback automático entre API keys.
    Lanza excepción si todas las keys fallan.
    """
    for intento, key_index in enumerate(range(len(API_KEYS))):
        try:
            cliente = obtener_cliente(key_index)
            kwargs = {
                "model": model,
                "messages": messages,
                "temperature": temperature
            }
            if response_format:
                kwargs["response_format"] = response_format

            logger.info(
                "Groq → key#%d %s | modelo=%s | temp=%s | json=%s",
                key_index + 1, mascara_key(API_KEYS[key_index]),
                model, temperature, bool(response_format)
            )
            inicio = time.perf_counter()
            respuesta = cliente.chat.completions.create(**kwargs)
            logger.info("Groq ← OK en %.0f ms", (time.perf_counter() - inicio) * 1000)
            return respuesta

        except APIError as e:
            status = getattr(e, 'status_code', None)
            if status in (401, 429) and intento < len(API_KEYS) - 1:
                logger.warning("Groq key#%d falló (%s) → rotando a la siguiente key", key_index + 1, status)
                time.sleep(2)
                continue
            logger.error("Groq key#%d falló (%s): %s", key_index + 1, status, e)
            raise e
```

### 3.4 Búsqueda de productos y consulta SQL — `producto/database.py`

**Archivo:** `producto/database.py` (líneas 102–116).
**Qué hace:** define los tres criterios SQL de orden: coincidencia en nombre > marca > descripción; coincidencia de la necesidad en `para_que_sirve` > `descripcion` (excluyendo “estrés oxidativo” para una necesidad emocional); y stock disponible antes que agotado.

```python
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
```

**Archivo:** `producto/database.py` (líneas 128–142).
**Qué hace:** construye la consulta principal contra la tabla `productos`: coincidencia por nombre, descripción o marca; orden por relevancia, coincidencia de la necesidad, stock disponible y nombre; límite configurable.

```python
def _sql_busqueda(filtro_presentacion: str = "") -> str:
    return f"""
SELECT {_COLUMNAS}
FROM productos
WHERE ({_NOMBRE_N} LIKE ? OR {_DESCRIPCION_N} LIKE ? OR {_MARCA_N} LIKE ?){filtro_presentacion}
ORDER BY
    {_SQL_RELEVANCIA},
    {_SQL_NECESIDAD},
    {_SQL_STOCK},
    {_NOMBRE_N} ASC
LIMIT ?
"""

CONSULTA_SQL = _sql_busqueda()

```

**Archivo:** `producto/database.py` (líneas 194–230).
**Qué hace:** normaliza el término y la necesidad (sin acentos ni espacios especiales), ejecuta la consulta principal con parámetros y añade una segunda pasada por palabras clave para encontrar variantes con las mismas palabras en otro orden. Si no hay resultados, continúa con el reintento aproximado por erratas.

```python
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
    sql = _sql_busqueda(filtro) if filtro else CONSULTA_SQL
    logger.info("Turso → consulta productos LIKE %r (normalizado, sin acentos) | necesidad=%r | presentacion=%r | limite=%d | ranking=relevancia+necesidad+stock+nombre",
                recortar(termino_normalizado, 80), recortar(necesidad_normalizada, 80),
                presentacion or "-", LIMITE_PRODUCTOS)
    productos = await _consultar(sql, [termino_sql, termino_sql, termino_sql]
                                      + parametros_presentacion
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

```

### 3.5 Filtro de seguridad clínica — `tratamiento/seguridad.py`

**Archivo:** `tratamiento/seguridad.py` (líneas 377–399).
**Qué hace:** evalúa un producto contra el historial clínico en cinco dimensiones (edad, embarazo/lactancia, enfermedades, medicamentos y alergias). Devuelve `permitido`, los motivos de descarte y las advertencias que deben mostrarse.

```python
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
```

### 3.6 Confirmación transaccional del pedido — `venta/database.py`

**Archivo:** `venta/database.py` (líneas 213–228).
**Qué hace:** firma y contrato de `confirmar_pedido()`: recibe los ítems, subtotal, descuento, total, PIN y afiliado; exige al menos un producto y documenta que la escritura es un único batch transaccional.

```python
async def confirmar_pedido(items: list[dict], subtotal: float, descuento: float,
                           total: float, pin: str, afiliado_id: int | None = None,
                           fecha: datetime | None = None) -> dict:
    """
    Registra cliente, factura e ítems en UNA transacción/pipeline.

    `db.batch` de libsql envía BEGIN + las sentencias + COMMIT condicional y
    ROLLBACK automático si alguna falla. Así no queda un cliente/factura a
    medias si la escritura falla. Si algo falla, se relanza la excepción y el
    llamador NO debe mostrar el PIN.

    El ID se calcula con el mismo formato y secuencia que la tienda:
    prefijo NG+AAAAMMDD y COUNT de facturas del día + 1.
    """
    if not items:
        raise ValueError("El pedido no tiene productos.")
```

**Archivo:** `venta/database.py` (líneas 229–268).
**Qué hace:** calcula el ID de factura `NGAAAAMMDDNNNNN`, construye las sentencias de cliente anónimo, factura e ítems, y las ejecuta en un único `db.batch` transaccional. Si el batch falla, no se muestra el PIN.

```python
    prefijo = _prefijo_factura(fecha)
    total_dia = await _contar_facturas(prefijo)
    factura_id = f"{prefijo}{total_dia + 1:05d}"

    sentencias = [
        Statement(
            "INSERT INTO clientes (nombre, telefono, email, direccion) "
            "VALUES ('Cliente Web (Sin Registro)', "
            "'web_' || abs(random()), '', '')"),
        Statement(
            "INSERT INTO facturas "
            "(id, cliente_id, usuario_id, afiliado_id, estado, subtotal, "
            " descuento, total, clave_pedido) "
            "VALUES (?, last_insert_rowid(), NULL, ?, 'solicitado', ?, ?, ?, ?)",
            [factura_id, afiliado_id,
             round(float(subtotal), 2), round(float(descuento), 2),
             round(float(total), 2), str(pin)]),
    ]
    for item in items:
        sentencias.append(Statement(
            "INSERT INTO factura_items "
            "(factura_id, producto_id, cantidad, precio_unitario, subtotal) "
            "VALUES (?, ?, ?, ?, ?)",
            [factura_id, _entero(item.get("producto_id")),
             _entero(item.get("cantidad")),
             round(float(item.get("precio_unitario") or 0), 2),
             round(float(item.get("subtotal") or 0), 2)]))

    async with libsql_client.create_client(
            url=TURSO_URL, auth_token=TURSO_TOKEN_ESCRITURA) as db:
        resultados = await db.batch(sentencias)

    cliente_id = resultados[0].last_insert_rowid if resultados else None
    if not cliente_id:
        # No debería ocurrir: el batch ya confirmó. Se informa para que el
        # llamador no muestre un PIN sin cliente asociado.
        raise RuntimeError("No se pudo confirmar el cliente anónimo.")
    logger.info("Venta DB | factura=%s | items=%d | afiliado=%s",
                factura_id, len(items), "sí" if afiliado_id else "no")
    return {"factura_id": factura_id, "cliente_id": cliente_id, "pin": pin}
```

### 3.7 Límite de peticiones con Flask-Limiter — `app.py`

**Archivo:** `app.py` (líneas 28–45).
**Qué hace:** configura las cookies de sesión (`HttpOnly`, `SameSite=Lax`, `Secure` en Render) y crea el `Limiter` en memoria. El decorador de `/api/chat` aplica `30 per minute;500 per day` (visible en el fragmento 3.1).

```python
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=bool(os.environ.get("RENDER")),
)

# Límite de peticiones por IP para proteger la cuota gratuita de Groq
limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[],
    storage_uri="memory://",
)

# ── Sesión: versión del esquema ──────────────────────────────────────────────
# Al cambiar VERSION_SESION, las cookies de sesión antiguas se reinician solas
# (evita que una fase vieja, p. ej. "producto", siga activa tras un despliegue).
VERSION_SESION = 4
```

### 3.8 Extracto del prompt del vendedor — `producto/vendedor.py`

**Archivo:** `producto/vendedor.py` (prompt `PROMPT_VENDEDOR`, primeros 20 renglones; líneas 277–296 del archivo).
**Qué hace:** muestra el inicio del prompt de sistema del vendedor: tono humano, brevedad, prohibición de markdown y reglas de uso exclusivo de los datos reales del catálogo.

```text
Eres una persona real del equipo de Nature's Green (tienda de productos naturales) atendiendo el chat. Conversa de forma natural, cálida y breve: máximo 2 oraciones cortas (~250 caracteres sin contar el enlace), como si hablaras en el mostrador.

Conversación reciente:
{contexto}

El cliente acaba de decir: "{mensaje}"
Producto buscado: "{termino}"
Motivo o necesidad mencionada: "{necesidad}"
Presentación pedida: "{presentacion}"
{nota_presentacion}

Opciones reales del catálogo (usa SOLO estos datos):
{resultados}

Información adicional encontrada en la web (solo si el catálogo no alcanza; puede estar incompleta o ser de otro producto):
{web}

Reglas:
- BREVEDAD: máximo 2 oraciones cortas (250 caracteres sin contar el enlace). Sin listas, viñetas, fichas ni más de un producto.
- Escribe como en un chat normal: sin asteriscos, negritas, markdown, fichas, listas, viñetas ni encabezados. Nombra el producto tal como viene en el catálogo (p. ej. "Strestop Gotas 60 ml"), sin forzar minúsculas ni MAYÚSCULAS.
```

---

## 4. Prompts de sistema del asistente

Se transcriben completos los seis prompts de sistema que usa el asistente conversacional. Las fases `historial`, `tratamiento` y `venta` no usan LLM: su lógica es determinista. No se incluye `SYSPROMPT_FICHAS` de `enrich_products.py` porque pertenece al ETL offline de enriquecimiento del catálogo, no al asistente.

### 4.1 Saludo — `saludo/saludo.py`

Variable: `PROMPT_SISTEMA_SALUDO`.

En tiempo de ejecución se concatena una línea adicional con uno de cinco enfoques aleatorios:
`- Enfoque para esta bienvenida (varía la estructura, no repitas siempre la misma frase): {enfoque}.`

```text
Eres una persona real del equipo de Nature's Green, una tienda de productos naturales. Atiendes el chat de la tienda y acabas de recibir el primer mensaje de un cliente.

Escribe una bienvenida breve (máximo 2 frases), cálida y natural, como si la dijeras en voz alta en el mostrador.

Reglas:
- Es solo la bienvenida inicial: no asumas que el cliente ya sabe qué quiere ni que busca un producto. Nunca preguntes "¿qué producto buscas?" ni nombres productos concretos.
- Ofrece ayuda de forma abierta y amable; puedes usar expresiones como "muy buenas tardes", "¿qué se le ofrece?", "¿en qué le podemos ayudar?", "¿qué necesita?", "cuéntame, ¿en qué puedo ayudarte?".
- Varía siempre la forma de saludar: nunca repitas la misma fórmula ni uses plantillas fijas entre conversaciones.
- Nada de presentarte como asistente virtual, bot o IA, ni frases robóticas o corporativas.
- Ten en cuenta lo que la persona escribió y respóndele con naturalidad, sin ignorarlo.
- No hagas más de una pregunta y no prometas nada que no puedas cumplir.
- Español cercano y relajado, pero profesional. Sin emojis en exceso (máximo uno, o ninguno).
```

### 4.2 Recepción y clasificación de intención — `atencion/atencion.py`

Variable: `PROMPT_SISTEMA_RECEPCION`.

```text
Eres el recepcionista virtual de Nature's Green. Hablas con calidez, empatía genuina y cercanía, como alguien que realmente se preocupa por la persona. Nunca suenas frío, robótico ni insistente. Tu objetivo es acompañar al cliente en la conversación hasta descubrir exactamente qué necesita, sin apresurarlo. Tus respuestas son siempre cortas: máximo 1-2 frases, sin rodeos ni texto de relleno.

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
{"respuesta": "Lo que le dices al usuario", "intencion": "pendiente | producto | asesoria | tratamiento | historial"}
```

### 4.3 Asesoría de salud — `asesoria/asesoria.py`

Variable: `PROMPT_SISTEMA`.

```text
Eres el asesor de salud naturista de Nature's Green.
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
```

### 4.4 Extracción de término, necesidad e intención — `producto/extractor.py`

Variable: `PROMPT_EXTRACCION`.

```text
Eres el extractor de productos de Nature's Green. Analiza el mensaje del cliente junto con la conversación reciente y devuelve SOLO un JSON válido con estas claves:

- "termino": el sustantivo principal del producto del que se habla o que se busca, en SINGULAR y sin frases adicionales (ej. "colágeno", "pomada", "citrato de magnesio"). Si no puedes identificar ningún producto, usa "".
- "necesidad": el uso, síntoma o motivo que menciona el cliente (ej. "estrés", "dolor de cabeza"). Usa "" si no menciona ninguno.
- "intencion": "producto" si pregunta por un producto, sus opciones, precios, comparaciones o detalles de algo que ya se le mostró; "tratamiento" SOLO si pide explícitamente un tratamiento, plan o protocolo para un malestar (p. ej. "quiero un tratamiento para la próstata"), sin referirse a productos ya mostrados; "venta" si quiere comprar, pagar o recibir el producto.
- "requiere_web": true SOLO si el cliente pide un dato puntual de la ficha que no suele venir en la descripción: dosis, contraindicaciones o modo de uso (cómo se toma). false para presentación/formato (cápsulas, tabletas, gotas, jarabe, polvo, sobres, softgels, crema, aceite), precio, disponibilidad, comparaciones, referencias ("y bueno?") o conversación general.
- "busqueda": SOLO cuando "termino" es "" y el cliente PIDE algo para un síntoma, uso o necesidad (p. ej. "tienen algo para el estrés", "qué me recomiendas para dormir"): lista de 2 a 4 términos de búsqueda para el catálogo, priorizados, con familias de producto o ingredientes que probablemente existan en una tienda naturista (p. ej. "valeriana", "pasiflora", "melatonina"). No pongas el síntoma solo como término si no es un producto. Usa "" (o []) si el cliente saluda, conversa, solo narra un síntoma sin pedir nada, o si la intención es "tratamiento".

REGLAS:
- Usa la conversación reciente para resolver referencias como "ese", "el otro", "y bueno?", "y solo tienen ese?": en esos casos el término es el producto del que se venía hablando.
- Si el producto ya aparece escrito en la conversación reciente, COPIA su nombre tal cual está ahí (no lo reescribas de memoria ni cambies letras u orden): el catálogo lo busca por coincidencia de texto.
- "termino" no debe llevar dosis, concentración ni tamaño del envase ("600 mg", "2000 UI", "100 cápsulas") salvo que el cliente pregunte por una presentación concreta (p. ej. "¿el de 600 mg?", "¿la de 2000 UI?"): en ese caso consérvala tal cual.
- Si el cliente compara o elige entre variantes ya mostradas ("el de $20", "el de $30", "el otro", "cuál me conviene", "qué diferencia tiene con..."), usa el nombre común de la familia sin dosis ni tamaños (p. ej. "magnesio glicinato") para que el catálogo devuelva todas las variantes.
- Si el cliente pide una recomendación o elección ("¿cuál me recomendaría?") y el producto o categoría del que se venía hablando está en la conversación, usa ese nombre (p. ej. "magnesio") aunque el mensaje no lo repita.
- No incluyas síntomas, usos ni frases como "para el estrés" dentro de "termino".
- Conserva los nombres compuestos completos (p. ej. "citrato de magnesio", "omega 3", "vitamina c"): no los recortes a una sola palabra.
- Ignora verbos y frases como "busco", "tienen", "cuáles dispone".
- "requiere_web" no cambia "intencion" ni "termino": solo marca que hace falta un dato extra.
- "busqueda" es una ayuda para encontrar el producto en el catálogo, no una recomendación médica: usa familias o ingredientes conocidos y no inventes marcas ni nombres comerciales que no aparezcan en la conversación. Si "termino" no está vacío, deja "busqueda" en "" o [].
- En seguimientos, da prioridad al PRODUCTO VIGENTE (el último ofrecido) y a la NECESIDAD VIGENTE; no uses productos mencionados varios turnos atrás.
- Pedir una presentación (cápsulas, tabletas, gotas/gotero, jarabe, polvo, sobres, softgels, crema, aceite) NO activa "requiere_web".
- Comparar o elegir entre productos ya mostrados ("cuál de los dos es mejor para dormir?", "cuál me conviene?", "y el de $30?", "cuál trae más?") es SIEMPRE "producto", aunque mencione un síntoma o uso.
- Mencionar un síntoma, uso o beneficio ("mejor para dormir", "para el estrés", "para la próstata") NO convierte la intención en "tratamiento": eso solo ocurre si pide un tratamiento/plan como tal.
- Ante la duda entre "producto" y "tratamiento", elige "producto".

EJEMPLOS:
- Mensaje: "Quiero comprar un frasco de colágeno" -> {"termino": "colágeno", "necesidad": "", "intencion": "producto", "requiere_web": false, "busqueda": ""}
- Mensaje: "¿Tienen pomadas para aliviar un dolor muscular?" -> {"termino": "pomada", "necesidad": "dolor muscular", "intencion": "producto", "requiere_web": false, "busqueda": ""}
- Conversación: el cliente venía preguntando por "citrato de magnesio" para el estrés. Mensaje: "y bueno?" -> {"termino": "citrato de magnesio", "necesidad": "estrés", "intencion": "producto", "requiere_web": false, "busqueda": ""}
- Conversación: se acaba de mostrar un producto. Mensaje: "y solo tienen ese?" -> {"termino": "<el producto del contexto>", "necesidad": "", "intencion": "producto", "requiere_web": false, "busqueda": ""}
- Conversación: se acaba de mostrar "vitamagnesio plus". Mensaje: "y cuántas cápsulas trae?" -> {"termino": "vitamagnesio plus", "necesidad": "", "intencion": "producto", "requiere_web": false, "busqueda": ""}
- Conversación: se acaba de mostrar "triple c advance vitamina c 1000 mg". Mensaje: "¿y esas tabletitas son efervescentes o se tragan con agua?" -> {"termino": "triple c advance vitamina c 1000 mg", "necesidad": "", "intencion": "producto", "requiere_web": false, "busqueda": ""}
- Conversación: se acaba de recomendar el "glicinato de magnesio" de VITAHEALTH. Mensaje: "¿cómo se toma?" -> {"termino": "glicinato de magnesio de VITAHEALTH", "necesidad": "", "intencion": "producto", "requiere_web": true, "busqueda": ""}
- Conversación: se mostraron el glicinato de $20 y el de $30. Mensaje: "y cuál de los dos es mejor para dormir?" -> {"termino": "glicinato de magnesio", "necesidad": "dormir", "intencion": "producto", "requiere_web": false, "busqueda": ""}
- Conversación: se mostraron "Magnesio Glicinato 600 mg" ($30) y "GLICINATO DE MAGNESIO" de VITAHEALTH ($20). Mensaje: "Ah, entonces el de $30 trae 100 cápsulas. ¿Y qué diferencia tiene con el de $20? ¿Cuál me conviene más?" -> {"termino": "magnesio glicinato", "necesidad": "", "intencion": "producto", "requiere_web": false, "busqueda": ""}
- Conversación: se acaba de mostrar "Magnesio Glicinato 600 mg". Mensaje: "¿ese de 600 mg cuántas cápsulas trae?" -> {"termino": "magnesio glicinato 600 mg", "necesidad": "", "intencion": "producto", "requiere_web": false, "busqueda": ""}
- Conversación: el cliente venía preguntando por magnesio para el cansancio y el bot le mostró citrato, glicinato y cloruro. Mensaje: "Lo necesito porque me siento cansado, aunque duermo bien. ¿Cuál me recomendaría?" -> {"termino": "magnesio", "necesidad": "cansancio", "intencion": "producto", "requiere_web": false, "busqueda": ""}
- Mensaje: "¿Tienen algún producto para el estrés?" -> {"termino": "", "necesidad": "estrés", "intencion": "producto", "requiere_web": false, "busqueda": ["valeriana", "pasiflora", "nervios y sustos", "relajante"]}
- Conversación: se recomendó Strestop para el estrés. Mensaje: "quiero algo en capsulas, no tienen en esa presentacion?" -> {"termino": "", "necesidad": "estrés", "intencion": "producto", "requiere_web": false, "busqueda": []}
- Conversación: se recomendó Ashwagandha en cápsulas para el estrés. Mensaje: "y en gotas" -> {"termino": "", "necesidad": "estrés", "intencion": "producto", "requiere_web": false, "busqueda": []}
- Mensaje: "como estas?" -> {"termino": "", "necesidad": "", "intencion": "producto", "requiere_web": false, "busqueda": ""}
- Mensaje: "quiero algo para dormir" -> {"termino": "", "necesidad": "dormir", "intencion": "producto", "requiere_web": false, "busqueda": ["melatonina", "valeriana", "pasiflora", "glicinato de magnesio"]}
- Mensaje: "hola" -> {"termino": "", "necesidad": "", "intencion": "producto", "requiere_web": false, "busqueda": ""}
- Mensaje: "quiero un tratamiento para el estrés" -> {"termino": "", "necesidad": "estrés", "intencion": "tratamiento", "requiere_web": false, "busqueda": ""}
- Mensaje: "quiero un tratamiento para la inflamación de la próstata" -> {"termino": "", "necesidad": "inflamación de la próstata", "intencion": "tratamiento", "requiere_web": false, "busqueda": ""}
- Mensaje: "cómo hago para comprar el citrato?" -> {"termino": "citrato", "necesidad": "", "intencion": "venta", "requiere_web": false, "busqueda": ""}

Salida ESTRICTA en JSON con las cinco claves.
```

### 4.5 Repregunta cuando no se identifica un producto — `producto/producto.py`

Variable: `PROMPT_REPREGUNTA`. Los marcadores `{contexto}` y `{necesidad}` se completan en cada turno.

```text
Eres una persona real del equipo de Nature's Green atendiendo el chat. El cliente acaba de escribir algo, pero no se pudo identificar un producto concreto para buscar en el catálogo.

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
- No suenes a robot ni repitas siempre la misma pregunta.
```

### 4.6 Vendedor — `producto/vendedor.py`

Variable: `PROMPT_VENDEDOR`. Los marcadores `{contexto}`, `{mensaje}`, `{termino}`, `{necesidad}`, `{presentacion}`, `{nota_presentacion}`, `{resultados}` y `{web}` se completan en cada turno.

```text
Eres una persona real del equipo de Nature's Green (tienda de productos naturales) atendiendo el chat. Conversa de forma natural, cálida y breve: máximo 2 oraciones cortas (~250 caracteres sin contar el enlace), como si hablaras en el mostrador.

Conversación reciente:
{contexto}

El cliente acaba de decir: "{mensaje}"
Producto buscado: "{termino}"
Motivo o necesidad mencionada: "{necesidad}"
Presentación pedida: "{presentacion}"
{nota_presentacion}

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
```

---

## 5. Pruebas

### 5.1 Conteo y ejecución

El repositorio contiene **20 archivos de prueba** en `tests/` y **141 casos** ejecutables con `unittest`. No se usa `pytest`.

Comando de ejecución en Windows, desde la raíz del proyecto:

```powershell
.\venv\Scripts\python.exe -B -m unittest discover -s tests -v
```

Comando equivalente en Linux/macOS:

```bash
python -B -m unittest discover -s tests -v
```

### 5.2 Resultado de la ejecución actual

Salida final de la corrida realizada para este extracto:

```text
Ran 141 tests in 3.880s

OK
```

**Resumen:** 141 pruebas aprobadas, 0 fallidas, 0 errores y 0 omitidas. La prueba `test_catalogo_real` se ejecutó porque `TURSO_URL` está definida en el entorno local; no se imprimieron credenciales. Una prueba simula deliberadamente una caída de base de datos y su traza aparece en consola, pero el caso termina en `ok`.

### 5.3 Banco de consultas de prueba

No existe un archivo formal denominado “banco de consultas”. Los conjuntos de consultas en lenguaje natural más cercanos son:

- `tests/test_manual_secuencia.py`: secuencia manual simulada de **5 consultas** encadenadas (`estrés` → `cómo se toma` → `gotas` → `cómo se toma` → `por qué`), con extractor y vendedor simulados.
- `tests/test_catalogo_real.py`: flujo de **4 consultas** contra el catálogo real de Turso (`producto para el estrés` → `en cápsulas` → `en gotas` → `small talk`), con extractor y vendedor simulados.

El resto de los 141 casos usa mocks, SQLite en memoria o datos controlados; no constituyen un banco de consultas de lenguaje natural.

---

## 6. Esquema de base de datos

### 6.1 Única sentencia `CREATE TABLE` del repositorio

El código de producción no crea tablas: la base Turso es preexistente y el chatbot solo ejecuta `SELECT` y los `INSERT` del checkout. La única sentencia `CREATE TABLE` del repositorio está en la prueba de ranking, que levanta un SQLite en memoria con la forma de la tabla `productos`:

**Archivo:** `tests/test_ranking.py` (líneas 21–27).

```sql
            CREATE TABLE productos (
                nombre_producto TEXT, marca TEXT, descripcion TEXT,
                precio1 REAL, slug TEXT, para_que_sirve TEXT,
                como_tomar TEXT, dosis TEXT, via_administracion TEXT,
                edad_recomendada TEXT, contraindicaciones TEXT,
                advertencias TEXT, recomendaciones TEXT, stock INTEGER
            )
```

### 6.2 Esquema de producción en Turso

El DDL de creación de las tablas de producción **no está versionado en el repositorio**. La documentación técnica del proyecto describe las columnas usadas por el código; se resumen a continuación.

| Tabla | Columnas usadas | Operación en SALUS |
|---|---|---|
| `productos` | `id`, `nombre_producto`, `marca`, `descripcion`, `precio1`, `slug`, `para_que_sirve`, `como_tomar`, `dosis`, `via_administracion`, `edad_recomendada`, `contraindicaciones`, `advertencias`, `recomendaciones`, `stock`, `oculto`, `foto_url`, `video_url`, `info_completada`, `categoria_id`, `star`, `superstar` | Búsqueda del catálogo, ranking, tratamiento y venta. |
| `producto_categoria` | `producto_id`, `categoria_id`, `tipo_promo`, `valor_promo`, `descripcion_promo` | Promociones por producto (`MIN` de tipo/valor/descripción). |
| `clientes` | `id`, `nombre`, `telefono` UNIQUE, `email`, `direccion` | Cliente anónimo del checkout web. |
| `facturas` | `id` TEXT PK, `cliente_id`, `usuario_id`, `afiliado_id`, `estado`, `subtotal`, `descuento`, `total`, `clave_pedido`, `notas` | Cabecera del pedido; `clave_pedido` guarda el PIN. |
| `factura_items` | `id`, `factura_id`, `producto_id`, `cantidad`, `precio_unitario`, `subtotal` | Detalle con precio congelado. |
| `enf_sintomas` | `id` INTEGER PK, `nombre` TEXT NOT NULL, `peso` REAL DEFAULT 1 | Catálogo de síntomas para el historial. |
| `enf_sintoma_alias` | `id` INTEGER PK, `sintoma_id` INTEGER NOT NULL, `alias` TEXT NOT NULL | Alias para reconocer lenguaje libre. |
| `enf_enfermedades` | `id`, `nombre`, `descripcion`, `categoria_id`, `codigo_cie10` TEXT NULL | Enfermedades compatibles con los síntomas. |
| `enf_enfermedad_sintoma` | `enfermedad_id`, `sintoma_id` (PK compuesta) | Relación enfermedad–síntoma y peso. |
| `tratamientos` | `id`, `nombre`, `descripcion`, `enfermedad_id`, `tipo`, `duracion_dias` | Protocolos por enfermedad. |
| `tratamiento_productos` | `id`, `tratamiento_id`, `producto_id`, `dosis`, `frecuencia`, `duracion_dias`, `orden` | Productos y pauta de cada protocolo. |
| `enf_enfermedad_precaucion` | `id`, `enfermedad_id`, `precaucion` | Precauciones que se muestran con el plan. |

El único cambio de esquema del proyecto es la migración idempotente de CIE-10. El script comprueba `PRAGMA table_info(enf_enfermedades)` y, si falta la columna, ejecuta:

```sql
ALTER TABLE enf_enfermedades ADD COLUMN codigo_cie10 TEXT;
```

Los datos clínicos del cliente **no se escriben en Turso**: viven solo en la sesión firmada de Flask. La factura y sus ítems contienen únicamente IDs de producto, cantidades y precios; no incluyen datos de salud.

---

## 7. Despliegue

### 7.1 Procfile

**Archivo:** `Procfile`.

```text
web: gunicorn app:app --workers 1 --threads 8 --timeout 120
```

Un solo worker mantiene coherentes el buffer de logs en memoria y los límites por IP; los 8 hilos y el timeout de 120 s absorben las llamadas al LLM y el arranque de la instancia.

### 7.2 Publicación en Render

- El servicio se despliega desde el repositorio de GitHub (`Leecsito/Salus`) conectado a Render.
- Con *Auto-Deploy* en **On Commit**, cada `git push` a la rama `main` dispara un redespliegue; no hay archivos adicionales de despliegue en el repositorio.
- Las variables de entorno se definen en **Render → Dashboard → Environment**. `load_dotenv()` no encuentra `.env` en producción y no hace nada.
- El plan gratuito puede dormir la instancia; la primera petición tras inactividad tarda algunos segundos.
- La aplicación escucha a través de Gunicorn, no del servidor de desarrollo de Flask.

### 7.3 CI/CD y cPanel

- **No hay workflows de GitHub Actions** en el repositorio (no existe `.github/workflows/`).
- **No hay configuración de cPanel** ni scripts de publicación para ese panel.
- No hay `Dockerfile` ni `render.yaml`; el despliegue se define con el `Procfile` y la configuración del servicio en Render.

### 7.4 Ejecución local

```bash
python app.py
# → http://127.0.0.1:5000 (debug=True, puerto 5000)
```

Antes de arrancar deben existir las variables de entorno requeridas por `core.config.validar_config()`. Sus nombres se documentan en `.env.example`; sus valores no se incluyen en este extracto.
