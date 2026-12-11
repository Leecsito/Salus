# SALUS — Documentación Técnica

**Proyecto:** Chatbot de atención al cliente y ventas para **Nature's Green** (tienda/farmacia naturista)  
**Tipo:** Aplicación web Flask con IA conversacional multi-fase (Saludo → Atención → Asesoría → Producto → Historial clínico → Tratamiento → Venta)
**Entorno de ejecución:** Python 3.11 (Windows / Linux)  
**Despliegue:** Render — https://salus-ctix.onrender.com  
**Tienda en línea:** https://www.naturesgreenec.com  
**Base de datos:** Turso (SQLite serverless) mediante `libsql-client`  
**Estado de conversación:** Flask `session` (cookie firmada con `SECRET_KEY`); `core/sesion.py` compacta el historial a texto y estado de producto (cookie < 3 KB tras 10 turnos). El historial clínico vive en la clave aparte `session['historial_clinico']` y nunca se escribe en Turso (LOPDP); `session['tratamiento_actual']` guarda solo un hash de firma clínica y si el plan ya se presentó; `session['venta_actual']` guarda el carrito y los datos del comprador (nombre/teléfono), nunca datos de salud
**Control de versiones:** Git / GitHub (`Leecsito/Salus`) — https://github.com/Leecsito/Salus

---

## 1. Stack Tecnológico

| Capa | Tecnología | Propósito |
|------|------------|-----------|
| **Lenguaje base** | Python 3.11 | Núcleo del servidor y de los módulos de IA |
| **Framework web** | Flask 3.x | Rutas HTTP, sesiones, renderizado de plantillas |
| **Servidor de producción** | Gunicorn | `Procfile`: `web: gunicorn app:app --workers 1 --threads 8 --timeout 120` (Render) |
| **IA / LLM** | GPT-OSS 20B (API de **Groq**, SDK `groq`) | Clasificación de intenciones, diálogo de asesoría, extracción del término y generación de respuestas |
| **Base de datos** | **Turso** (SQLite serverless) vía `libsql-client` | Catálogo de productos de Nature's Green |
| **Búsqueda web** | **Tavily** (REST con `httpx`) | Respaldo cuando la DB no alcanza (datos puntuales o 0 resultados), con filtro de producto exacto y caché en memoria |
| **Configuración** | `python-dotenv` + variables de entorno | Credenciales y secretos (única fuente: `core/config.py`) |
| **Estado de sesión** | Flask `session` (cookie firmada con `SECRET_KEY`; no cifrada) | Guarda `fase`, un estado compacto de producto, los últimos turnos de texto y el historial clínico en una clave propia (cookie < 3 KB tras 10 turnos; el historial clínico se acota a 7 campos de 240 caracteres y 8 síntomas) |
| **Frontend** | HTML5, CSS3 vanilla, JavaScript (Fetch API) | Interfaz de chat minimalista |
| **Protección** | Flask-Limiter | Límite de peticiones por IP en `/api/chat` (protege la cuota de Groq) |
| **Observabilidad** | `logging` estándar + buffer en memoria + panel en el frontend | Traza cada petición: módulo, prompt/modelo, key usada, tiempos, decisiones y errores |
| **Hosting** | **Render** (plan gratuito) | Despliegue desde Git con Gunicorn |

Modelo Groq usado en el diálogo (saludo, atención, asesoría, vendedor y repregunta): `openai/gpt-oss-20b` (`GROQ_MODEL`). El **extractor** usa un modelo propio (`GROQ_MODEL_EXTRACCION`, default `openai/gpt-oss-120b`) para repartir la cuota diaria de tokens (cada modelo tiene su propio TPD en Groq).

---

## 2. Estructura de Directorios

```
Salus/
│
├── app.py                       # Solo rutas Flask: validación, despacho a flujo.py y JSON
├── flujo.py                     # Orquestador: registro de fases y despacho de transiciones
├── Procfile                     # Instrucción de arranque para Render (gunicorn con timeout/workers)
├── requirements.txt             # Dependencias Python del proyecto (versiones fijadas)
├── .env.example                 # Plantilla de variables de entorno para desarrollo local
├── DOCUMENTACION.md             # Documentación técnica central (este archivo)
├── enrich_products.py           # Herramienta offline: limpia/enriquece la tabla productos (Tavily + Groq)
├── migracion_cie10.py           # Migración idempotente: agrega enf_enfermedades.codigo_cie10
│
├── core/                        # Infraestructura compartida (sin lógica de negocio)
│   ├── config.py                # Configuración central: único lugar que lee variables de entorno
│   ├── groq_cliente.py          # Cliente Groq único: fallback de API Keys ante 401/429
│   ├── necesidades.py           # Detección local de necesidades concretas (atención/asesoría)
│   ├── sesion.py                # Compacta la cookie: estado + últimos 4 turnos de texto
│   └── logs.py                  # Logging: consola + buffer en memoria para /api/logs
│
├── saludo/                      # FASE 0 — Saludo inicial generado por LLM
│   └── saludo.py                # Saludo humano y variado; pasa a la fase atención
│
├── atencion/                    # FASE 1 — Atención (antes main.py): clasifica la intención
│   └── atencion.py
│
├── asesoria/                    # FASE 2 — Asesor de salud
│   └── asesoria.py              # Prompt del asesor + orquestación de la conversación
│
├── producto/                    # FASE 3 — Búsqueda y venta de productos
│   ├── producto.py              # Orquestador del componente + responder() estándar
│   ├── contexto.py              # Últimos N turnos como transcript para extractor/vendedor
│   ├── extractor.py             # Extrae término, necesidad, intención y requiere_web (con contexto)
│   ├── database.py              # Consulta el catálogo en Turso (LIMITE_PRODUCTOS filas)
│   ├── vendedor.py              # Respuesta de ventas conversacional (sin ficha)
│   └── buscador.py              # Respaldo web (Tavily): filtro de producto exacto + caché
│
├── tratamiento/                 # FASE 4 — Tratamiento (implementado)
│   ├── tratamiento.py           # Enfermedades, protocolos, seguridad, transiciones
│   ├── database.py              # SELECT de enfermedades/tratamientos/productos/precauciones
│   └── seguridad.py             # Filtro determinista edad/embarazo/enfermedad/medicamento/alergia
├── venta/                       # FASE 5 — Carrito y cierre web (implementado)
│   ├── venta.py                 # Flujo de carrito, datos del cliente y confirmación
│   ├── preparacion.py           # Semilla de productos que dejan tratamiento/producto
│   ├── precios.py               # Promociones y subtotales (misma regla que la tienda)
│   ├── database.py              # SELECT de productos/promos + batch de escritura
│   └── whatsapp.py              # Mensaje y enlace de WhatsApp del pedido
├── historial/                   # FASE 6 — Historial clínico (implementado)
│   ├── historial.py             # Dos modos, intake de 7 campos, validación y salto a tratamiento
│   └── sintomas.py              # Reconoce síntomas contra enf_sintomas/enf_sintoma_alias (solo SELECT)
│
├── templates/
│   └── index.html               # Interfaz web del chat
│
├── static/
│   ├── style.css                # Estilos (tema verde, burbujas, animaciones)
│   └── script.js                # Lógica cliente: Fetch API, indicador de escritura, reset
│
└── eval/                        # Evaluación de tesis (Fase 6, ISO/IEC 25010)
    ├── simulador.py             # 100 consultas: latencia, recursos y validación
    ├── monitor_disponibilidad.py# Monitor de Render cada 60 s (máx. 8 h)
    ├── tolerancia.py            # Fallos controlados: keys, 429, Tavily y Turso
    ├── recuperacion.py          # Reinicio del servidor y corte/restauración de Turso
    ├── analisis.py              # resumen.json, tablas.xlsx, gráficos e informe
    ├── comun.py                 # Utilidades compartidas (CSV, servidor, validación)
    ├── mock_groq.py             # Mock local de Groq para pruebas de fiabilidad
    ├── revision_manual.py       # Veredictos manuales de falsos negativos
    ├── comparar_busqueda.py     # Comparación antes/después del ranking
    ├── consultas_100.json       # 100 consultas (35 bajo / 35 medio / 30 alto)
    ├── requirements-eval.txt    # psutil, matplotlib, openpyxl y waitress
    ├── CHECKLIST_DESPLIEGUE.md  # Estado de los puntos de despliegue
    ├── PROGRESO.md              # Bitácora de la ejecución nocturna
    ├── REVISION_CASOS.md        # Revisión manual de los casos en revisar
    ├── COMPARACION_BUSQUEDA.md  # Antes/después del ranking por necesidad
    ├── INFORME_RESULTADOS.md    # Capítulo de resultados generado desde los CSV
    └── resultados/              # CSV, resumen.json, tablas.xlsx y PNG generados
```

> Cada paquete (`core/`, `saludo/`, `atencion/`, `asesoria/`, `producto/`, `tratamiento/`, `venta/`, `historial/`) incluye un `__init__.py` vacío.

### Convenciones de nombres

| Patrón | Significado |
|--------|-------------|
| `app.py` | Único punto de entrada web. Solo valida peticiones y serializa JSON; **no conoce fases**. |
| `flujo.py` | Orquestador central: mapa `FASES`, `FASE_INICIAL` y `despachar()`. Único lugar con transiciones. |
| `core/` | Infraestructura compartida (config, cliente Groq, logging). Sin lógica de negocio. |
| `<componente>/<componente>.py` | Componente de fase. Expone `responder(mensaje, historial) -> (respuesta, siguiente_fase, historial)`. |
| `producto/<verbo>or.py` (`extractor`, `vendedor`, `buscador`) | Helpers con una única responsabilidad dentro del componente producto. |
| `__init__.py` | Presente (y vacío) en cada paquete; solo marca el paquete. |

### Cómo agregar un componente nuevo

1. Crear el paquete `nuevo/` con `__init__.py` y `nuevo/nuevo.py` que exponga `responder(mensaje, historial) -> (respuesta, siguiente_fase, historial)` (documentar en la docstring si internamente es `async`).
2. Registrarlo en `FASES` de `flujo.py`. `app.py` **no se toca**.
3. Actualizar esta documentación (directiva obligatoria).

---

## 3. Arquitectura del Sistema

### A. Máquina de estados de fases (`session['fase']`)

El estado de la conversación vive en la **sesión de Flask**, lo que permite que cada petición HTTP sea independiente (el servidor no guarda estado en memoria, requisito para Gunicorn/Render).

```
                    ┌─────────────────────────────────────┐
                    │           session['fase']           │
                    │    (saludo por defecto al inicio)   │
                    └──────────────────┬──────────────────┘
                                       │  flujo.despachar()
        ┌──────────────┬───────────────┼───────────────┬──────────────────┐
        ▼              ▼               ▼               ▼                  │
   ┌──────────┐  ┌────────────┐  ┌────────────┐  ┌────────────┐   ┌──────────────┐
   │  saludo  │  │  atencion  │  │  asesoria  │  │  producto  │   │ tratamiento/ │
   │saludo.py │  │atencion.py │  │asesoria.py │  │producto.py │   │ venta /      │
   │ LLM:     │  │ clasifica  │  │ indaga si  │  │extractor→  │   │ historial    │
   │ saluda   │  │ intención  │  │ falta dato │  │database→   │   │ (hist./trat. │
   └────┬─────┘  └─────┬──────┘  └─────┬──────┘  │vendedor    │   └──────────────┘
        │              │               │         └────────────┘
        │ siempre      │ intención ∈   │ estado ==
        │ → atención   │ {producto,    │ "producto_encontrado"
        │              │  asesoria,    │ (busca y responde solo producto)
        │              │  historial,   │
        │              │  tratamiento  │
        │              │   → historial}│
         ▼              ▼               ▼
      pasa a        cambia fase +   cambia fase
      atención      limpia historial

                         POST /api/reset → session.clear() (vuelve a saludo)
```

> [!IMPORTANT]
> La fase `tratamiento` **nunca se alcanza directo**: una petición explícita de tratamiento se deriva a `historial` (modo recopilación de antecedentes) y solo `historial` puede pasar a `tratamiento`, con el intake validado en la sesión (guarda central en `flujo.py`). Regla de negocio vigente.

### B. Flujo de una petición `POST /api/chat`

1. **Validación:** `app.py` exige JSON con el campo `mensaje` no vacío (400 si falla).
2. **Inicialización:** si no existe `session['fase']`, se inicializa en `saludo` con `historial = []`.
3. **Despacho:** `app.py` compacta el historial (`core.sesion.compactar_historial`), llama a `flujo.despachar(fase, mensaje, historial)`, que busca el componente en el mapa `FASES` y ejecuta su `responder`. El componente devuelve `(respuesta, siguiente_fase, historial)`; `app.py` guarda la fase y **vuelve a compactar** el historial antes de persistirlo.
4. **Comportamiento por componente:**
   - `saludo` → genera un saludo con LLM (solo al inicio) y devuelve `siguiente_fase="atencion"` con historial vacío.
   - `atencion` → clasifica la intención. Si hay necesidad concreta con pedido, hace handoff directo a producto sin LLM. Si es `pendiente`/error permanece en `atencion`; si el cliente pide asesoría o historial, **vacía el historial** y cambia a esa fase; si pide un **tratamiento**, lo deriva a `historial`. Cuando pasa a producto, devuelve solo la respuesta del catálogo.
   - `asesoria` → si ya hay una necesidad concreta en el mensaje o el historial, pasa directo a producto sin preguntar síntomas. Si el asesor confirma `producto_encontrado`, ejecuta la búsqueda y devuelve solo la respuesta comercial; si sigue indagando, permanece en `asesoria`.
   - `producto` → cada mensaje dispara una nueva búsqueda. Guarda `producto_actual` (nombre+slug) y `ofrecidos_recientes[2]` en todos los turnos, usa el término explícito del extractor aunque no esté literal, resuelve “el gotero”/“el de cápsulas”/“el primero” contra los dos últimos y elige el vigente por el enlace/recomendación del vendedor. Compacta el historial. Si el cliente pide un dato puntual (`requiere_web`, incluido “cada cuánto”) o Turso no devuelve resultados, consulta Tavily como respaldo y solo usa fragmentos del producto exacto. Si el extractor detecta **tratamiento**, responde una transición y deriva a `historial` (nunca a `tratamiento`). Si detecta **venta**, deja la semilla del producto elegido y pasa a `venta`. Si hace una pregunta (sin término), la fase no cambia y el estado queda `null`.
   - `historial` → dos modos. En **consulta** muestra los datos clínicos guardados en la sesión; en **recopilación** pide uno por uno síntomas, duración, edad, embarazo/lactancia, enfermedades, medicamentos y alergias, reconoce síntomas contra Turso y guarda todo solo en `session['historial_clinico']`. Valida los mínimos (síntomas, edad y medicamentos), vuelve a pedir lo que falte y, al completar el intake, devuelve `siguiente_fase="tratamiento"`. La conversación de esta fase no se persiste en `session['historial']`.
   - `tratamiento` → lee `session['historial_clinico']` (solo con intake validado), busca hasta 3 enfermedades por suma de peso de síntomas, trae sus tratamientos/productos/precauciones, aplica el filtro de seguridad siempre activo y el filtro de disponibilidad desactivado por defecto. Presenta el plan con CIE-10, precauciones y aviso profesional. Si hay señales de gravedad o no hay coincidencias/productos seguros, recomienda acudir a un profesional y no propone productos. Pasa a `venta` si el cliente acepta y a `producto` si pregunta por un producto (handoff en el mismo turno).
   - `venta` → arma el carrito con la semilla que dejan `tratamiento` (productos seguros del plan) o `producto` (producto elegido), carga precios/promos actuales, muestra el resumen y permite cambiar cantidades/quitar ítems. Al entrar desde `producto` o `tratamiento`, `flujo.py` hace handoff y arma el carrito en el mismo turno, para que el siguiente mensaje («pon 2», «continuar») se interprete como una instrucción. Pide nombre y teléfono, y al confirmar registra cliente anónimo + factura + ítems en un único `db.batch` transaccional (`TURSO_TOKEN_ESCRITURA`). Devuelve el N° de pedido, PIN y enlace de WhatsApp; al terminar pasa a `atencion` o a `producto` si el cliente quiere agregar algo más. No guarda datos de salud en la factura, ítems, notas ni logs.
   - **Fase desconocida** → `flujo` reinicia a `saludo` con historial vacío.
5. **Respuesta:** JSON `{ "respuesta", "fase" }`.
6. **Errores:** cualquier excepción se captura y se devuelve como JSON (nunca HTML), con un mensaje genérico al usuario; el detalle queda solo en los logs del servidor.
7. **Rate limiting:** `/api/chat` está limitado a 30 peticiones/minuto y 500/día por IP. Al superarlo se devuelve `429` en JSON.

### C. Tabla de transiciones

| Fase actual | Condición de salida | Nueva fase | Efecto adicional |
|-------------|---------------------|-----------|------------------|
| `saludo` | siempre | `atencion` | `historial = []`; el primer mensaje solo da contexto al saludo |
| `atencion` | `intencion == "producto"` o necesidad concreta con pedido | `producto` (o `venta` si producto lo detecta) | handoff: búsqueda en el mismo turno; devuelve **solo** la respuesta de producto; conserva el historial de producto |
| `atencion` | `intencion ∈ {asesoria, historial}` | la intención | `historial = []` |
| `atencion` | `intencion == "tratamiento"` | `historial` | `historial = []`; frase de transición que avisa que revisará los antecedentes |
| `atencion` | `intencion ∈ {pendiente, error}` | `atencion` | se conserva el historial |
| `asesoria` | necesidad concreta en mensaje o historial | `producto` | handoff directo sin LLM; devuelve solo la respuesta de producto |
| `asesoria` | `estado == "producto_encontrado"` | `producto` | búsqueda y respuesta de producto; descarta la recomendación textual del asesor |
| `asesoria` | `estado ∈ {consultando, error}` | `asesoria` | se conserva el historial |
| `producto` | `intencion == "tratamiento"` | `historial` | responde la transición (sin buscar) y limpia historial; **no** entra a `tratamiento` |
| `producto` | `intencion == "venta"` | `venta` | handoff: arma el carrito y muestra el resumen en el mismo turno; el siguiente mensaje se interpreta sobre el carrito; limpia historial |
| `producto` | sin término (repregunta) | `producto` | pregunta sin cambiar de fase (evita saltar de módulo al preguntar) |
| `producto` | resto de mensajes | `producto` | mantiene el historial para resolver referencias ("y bueno?") |
| `tratamiento` | sin `historial.intake_validado()` | `historial` | respuesta `MENSAJE_SIN_DATOS`; no consulta ni propone nada |
| `tratamiento` | primer turno o petición de ver el plan | `tratamiento` | presenta el plan, precauciones, CIE-10 y aviso; guarda `presentado=True`; `historial=[]` |
| `tratamiento` | señales de gravedad, sin enfermedades o sin productos seguros | `tratamiento` | recomienda acudir a un profesional y **no propone productos** |
| `tratamiento` | el cliente acepta y hay productos seguros presentados | `venta` | handoff: carrito y resumen en el mismo turno; deja semilla con los `producto_id` seguros; `historial=[]` |
| `tratamiento` | pregunta por un producto concreto | `producto` | handoff en el mismo turno; devuelve solo la respuesta de producto |
| `tratamiento` | resto de mensajes | `tratamiento` | repregunta breve o cierre; no repite el plan salvo que lo pida |
| `venta` | primera llamada con semilla | `venta` | carga productos/promos y muestra resumen; permite ajustar cantidades/quitar |
| `venta` | “continuar”/“sí” en resumen | `venta` | pide nombre y luego teléfono; con ambos, pide confirmación |
| `venta` | confirmación correcta | `atencion` | registra cliente/factura/ítems en una transacción y devuelve ID+PIN+WhatsApp; limpia carrito |
| `venta` | pide agregar otro producto | `producto` | conserva carrito y marca `venta_agregando`; el siguiente producto se suma |
| `venta` | cancelar | `atencion` | limpia el carrito y vuelve a atención |
| `venta` | falla la escritura | `venta` | no muestra PIN; conserva carrito y pide “reintentar” |
| `historial` | petición de consulta/expediente | `historial` | modo `consulta`: muestra el resumen de la sesión; no cambia de fase |
| `historial` | falta un campo del intake | `historial` | modo `recopilacion`: guarda lo respondido y pregunta el siguiente campo; si es un mínimo, repite la pregunta |
| `historial` | siete campos recorridos y mínimos completos (o el cliente pide continuar con los mínimos cubiertos) | `tratamiento` | guarda `completado=True`; `flujo.py` hace handoff y presenta el plan en el mismo turno; `historial=[]` |
| `historial` | intento de tratamiento con intake incompleto | `historial` | guarda central de `flujo.py`: responde `TRANSICION_INTAKE_INCOMPLETO` |
| cualquiera distinto de `historial` y `tratamiento` | intento de entrar a `tratamiento` | `historial` | guarda central de `flujo.py`: bloquea la transición, responde una transición y limpia el historial |
| `tratamiento` | `siguiente_fase == "tratamiento"` (permanecer) | `tratamiento` | la guarda no bloquea la permanencia; se devuelve el plan o la repregunta |
| cualquiera | `POST /api/reset` | sesión nueva → `saludo` | `session.clear()` |
| fase desconocida | siguiente petición | `saludo` | historial vacío (reinicio defensivo) |

---

## 4. Módulos en Detalle

### [Core] `core/config.py` — Configuración central

- **Propósito:** ÚNICO lugar del proyecto que lee variables de entorno. Todos los módulos hacen `from core.config import ...`.
- **Carga:** `load_dotenv()` para desarrollo local (en Render las variables se inyectan directo; `.env` no existe).
- **Variables exportadas:**

| Variable | Origen | Descripción |
|----------|--------|-------------|
| `API_KEYS` | `GROQ_API_KEYS` | Lista de keys de Groq separadas por coma (`"key1,key2,key3"`). Habilita el fallback ante HTTP 401 (key inválida) y 429 (rate limit). |
| `MODELO` | `GROQ_MODEL` | Modelo Groq del diálogo (saludo, atención, asesoría, vendedor, repregunta). Default: `openai/gpt-oss-20b`. |
| `MODELO_EXTRACCION` | `GROQ_MODEL_EXTRACCION` | Modelo del extractor (`producto/extractor.py`). Default: `openai/gpt-oss-120b`. Separado para repartir la cuota diaria de tokens (TPD por modelo). |
| `HISTORIAL_TURNOS` | `HISTORIAL_TURNOS` | Turnos recientes usados como contexto por extractor y vendedor, y máximo de turnos de texto conservados en la cookie. Default: `4`. |
| `LIMITE_PRODUCTOS` | `LIMITE_PRODUCTOS` | Máximo de productos que devuelve Turso y recibe el vendedor. Default: `6`. |
| `MODO_PRUEBA` | `MODO_PRUEBA` | Activa el modo de prueba que limita el catálogo y las enfermedades a los IDs indicados. Default: `False`; acepta `1`, `true` y `sí` (sin distinguir mayúsculas). |
| `PRUEBA_PRODUCTOS_IDS` | `PRUEBA_PRODUCTOS_IDS` | IDs de productos permitidos en modo de prueba, separados por coma. Si `MODO_PRUEBA` está activo y la lista queda vacía, la app no arranca. |
| `PRUEBA_ENFERMEDADES_IDS` | `PRUEBA_ENFERMEDADES_IDS` | IDs de enfermedades permitidas en modo de prueba, separados por coma. Si `MODO_PRUEBA` está activo y la lista queda vacía, la app no arranca. |
| `TAVILY_API_KEY` | `TAVILY_API_KEY` | Key de Tavily para el respaldo web. **Opcional**: sin ella la búsqueda web se omite y se responde solo con Turso. |
| `WEB_MAX_RESULTADOS` | `WEB_MAX_RESULTADOS` | Resultados pedidos a Tavily por consulta. Default: `4`. |
| `WEB_CACHE_TTL` | `WEB_CACHE_TTL` | TTL del caché de búsquedas web, en segundos. Default: `21600` (6 h). |
| `WEB_CACHE_MAX` | `WEB_CACHE_MAX` | Máximo de consultas guardadas en el caché web. Default: `200`. |
| `TURSO_URL` | `TURSO_URL` | URL de la base de datos Turso (HTTPS para `libsql_client`). |
| `TURSO_TOKEN` | `TURSO_TOKEN` | Token de lectura de Turso para catálogo, historial y tratamiento. |
| `TURSO_TOKEN_ESCRITURA` | `TURSO_AUTH_TOKEN` / `TURSO_TOKEN_ESCRITURA` | Token con permiso de escritura para `venta`. Si se omite, cae a `TURSO_TOKEN`; con un token de solo lectura la confirmación falla de forma segura (sin PIN). |
| `SECRET_KEY` | `SECRET_KEY` | Clave de firma de la cookie de sesión. **Obligatoria**, sin default. |
| `LOGS_TOKEN` | `LOGS_TOKEN` | Token opcional de `/api/logs` y `/api/logs/clear`. Si está vacío, el panel queda abierto (desarrollo). |
| `EVAL_SIMULAR_PEDIDO` | `EVAL_SIMULAR_PEDIDO` | Si está activo (`1`, `true`, `sí`), `venta/database.confirmar_pedido` no escribe en Turso y devuelve un ID `NGSIM` + fecha + secuencia. Solo para la evaluación de tesis; apagado por defecto. |
| `LIMITE_CHAT` | `EVAL_LIMITE_CHAT` | Límite de `/api/chat`; default `"30 per minute;500 per day"`. La instancia local de evaluación lo sube a `"1000 per minute;10000 per day"` para las pruebas de tolerancia. |
| `GROQ_BASE_URL` | `GROQ_BASE_URL` | Base URL alternativa del SDK de Groq. Solo la usan las pruebas de tolerancia para apuntar a un mock local; vacío = API oficial. |

- **`validar_config()`:** lanza `EnvironmentError` con el detalle de las variables faltantes. **Se invoca al importar `app.py`**: si falta alguna variable crítica, el arranque falla con un error claro en logs. Si `MODO_PRUEBA` está activo, exige que `PRUEBA_PRODUCTOS_IDS` y `PRUEBA_ENFERMEDADES_IDS` tengan al menos un ID y registra un `INFO` con el resumen: `MODO_PRUEBA activo: N productos, M enfermedades`.

### [Fase 1] `atencion/atencion.py` — Atención (clasificación de intención)

- **Propósito:** Primer contacto conversacional tras el saludo. Conversa con empatía y clasifica la necesidad del cliente.
- **Firma:** `responder(mensaje_usuario, historial) → (respuesta, siguiente_fase, historial)`. `siguiente_fase` es `"producto" | "asesoria" | "historial"` si la intención es explícita, o `"atencion"` si sigue `pendiente` o hubo error. Si la intención es `"tratamiento"`, devuelve `"historial"` (regla de negocio: todo tratamiento pasa primero por el historial clínico).
- **Prompt (`PROMPT_SISTEMA_RECEPCION`):** recepcionista cálido, respuestas de máximo 1-2 frases. Define las 4 rutas + estados:
  - `"pendiente"` — aún no hay petición explícita (saludos, síntomas narrados, temas ajenos, "no sé qué hacer").
  - `"producto"` — el cliente nombra un producto/marca/compuesto exacto **o** expresa una necesidad concreta y pide algo para ella ("qué tienen para el estrés", "algo para dormir", "solo estrés").
  - `"asesoria"` — pide ayuda sin una necesidad concreta ("me siento mal", "no sé qué tomar"); solo aquí se indagan síntomas.
  - `"tratamiento"` — pide explícitamente un tratamiento/plan/protocolo (p. ej. "quisiera un tratamiento natural para la próstata"); que mencione síntomas no basta. Se deriva a `historial`.
  - `"historial"` — pide explícitamente abrir/gestionar su expediente clínico.
- **Regla estructural clave (solo prompt):** el prompt pide que, si la respuesta del bot contiene una pregunta, la intención sea `pendiente`. El código no lo verifica; no es una guardia dura. La guardia local solo asume producto cuando hay una necesidad concreta **y** un pedido (o un mensaje breve de necesidad), no por mencionar un síntoma aislado.
- **Guardia local:** si `pide_producto_para_necesidad(mensaje)` es verdadero (`core/necesidades.py`), se hace handoff directo a producto **antes del LLM**: no hay recomendación de atención ni se pregunta “¿qué síntomas?”. Los pedidos de tratamiento/compra quedan excluidos.
- **Prohibición de recomendar:** el prompt prohíbe sugerir tés, infusiones, remedios caseros, marcas, productos concretos, dosis o beneficios antes de consultar el catálogo.
- **Salida del modelo:** JSON estricto (`response_format={"type": "json_object"}`), `temperature=0.3`.
- **Handoff a producto:** si hay necesidad concreta o `intencion == "producto"`, ejecuta `producto.responder(mensaje_usuario, historial_limpio)` en el mismo turno, donde `historial_limpio = ultimos_mensajes_texto(...)`: solo texto, sin el prompt de atención ni el JSON del clasificador. Devuelve **solo la respuesta de producto** (nunca `respuesta_ia + resultado`) y conserva el historial/estado que devuelve producto. Si la búsqueda falla, responde un mensaje genérico de catálogo no disponible, sin recomendación.
- **Transición:** al cambiar de fase (salvo el handoff) devuelve `historial = []` (cada fase arranca con su propio prompt de sistema); si permanece en `atencion` lo conserva. El prompt se reinyecta en cada llamada y `app.py` compacta la cookie antes de guardarla.
- **Errores:** delegado en `core/groq_cliente.py`; el módulo registra el error y devuelve un mensaje genérico con `siguiente_fase="atencion"`.

### [Fase 2] `asesoria/asesoria.py` — Asesor de salud

- **Propósito:** Indagar síntomas **solo cuando no hay una necesidad concreta** y, cuando corresponda, pasar a producto. Ya no recomienda productos por su cuenta.
- **Firma:** `responder(mensaje_usuario, historial) → (respuesta, siguiente_fase, historial)`.
- **Estados internos:** `"consultando"` (sigue indagando → permanece en `asesoria`), `"producto_encontrado"` (pasa a `producto`).
- **Guardia local:** si `pide_producto_para_necesidad(mensaje)` o `historial_tiene_necesidad(historial)` es verdadero, hace handoff directo a producto **sin llamar al LLM**: no vuelve a preguntar “¿qué síntomas?” cuando el cliente ya dijo “estrés”, “dolor”, etc.
- **Búsqueda inmediata:** con `producto_encontrado`, llama a `producto.responder(producto_sugerido, historial_limpio)` y devuelve **solo la respuesta de producto**, sin concatenar la recomendación del asesor. Si la búsqueda falla, responde un mensaje genérico de catálogo no disponible.
- **Prompt (`PROMPT_SISTEMA`, actualizado):** preguntas amables de máximo 2 oraciones solo si falta contexto; prohíbe nombrar tés, infusiones, remedios, marcas, productos concretos, dosis o beneficios antes de consultar el catálogo; prohíbe “te recomiendo…” y “revisaré el stock”. Salida JSON estricta, `temperature=0.3`. `producto_sugerido` es una familia/ingrediente interno para la búsqueda.
- **Delegación:** todas las llamadas al LLM pasan por `core/groq_cliente.py`.

### [Core] `core/groq_cliente.py` — Cliente Groq compartido

- **Propósito:** Único lugar que crea clientes Groq y maneja el fallback entre API keys. Lo consumen `saludo/`, `atencion/`, `asesoria/` y `producto/` (`extractor` y `vendedor`).
- **Función:** `llamar_groq(messages, model=MODELO, temperature=0.3, response_format=None)`. `MODELO` se define en `core/config.py` (default `openai/gpt-oss-20b`, configurable con `GROQ_MODEL`); el extractor pasa `MODELO_EXTRACCION` (`GROQ_MODEL_EXTRACCION`, default `openai/gpt-oss-120b`).
- **Comportamiento:** recorre `API_KEYS` en orden; ante `APIError` 401 (key inválida) o 429 (rate limit) espera 2 s y reintenta con la siguiente key. Si todas fallan, **relanza** la excepción (cada módulo de fase la captura, la registra en logs y devuelve un mensaje genérico con estado `error`). Los reintentos internos del SDK quedan desactivados (`max_retries=0`) para no duplicar esperas ocultas. Helper `es_limite_diario(error)`: detecta el 429 por tokens/día (TPD) para no reintentar lo que no se recupera hasta la renovación de cuota.
- **Trazabilidad:** registra en logs la key usada (enmascarada, nunca completa), el modelo, la temperatura, si pide JSON, la latencia de cada llamada y cada rotación de key (`WARNING`).

### [Core] `core/sesion.py` — Compactación de la cookie

- **Propósito:** evitar que el historial completo (prompts de fase de ~5 KB y JSON de clasificación) llene la cookie firmada de Flask.
- **Función:** `compactar_historial(historial, turnos=HISTORIAL_TURNOS) → list[dict]`.
- **Qué conserva:** solo mensajes `user`/`assistant`; convierte el JSON interno de atención/asesoría a su `respuesta` visible; recorta cada mensaje a `MAX_CARACTERES_MENSAJE = 300`; conserva únicamente el último mensaje `system` con `__salus_estado__`; deja los últimos `turnos*2` mensajes.
- **Dónde se usa:** `app.py` al leer y escribir la sesión; `producto/producto.py` al guardar el estado; `producto/contexto.py` para el transcript. Es idempotente.
- **Medición:** el test `tests/test_sesion_compacta.py` simula 10 turnos con texto poco comprimible y exige una cookie **< 3 KB** (medida real del test: ~1,65 KB; el límite práctico del navegador es ~4 KB).

### [Core] `core/necesidades.py` — Detección local de necesidades

- **Propósito:** decidir en atención y asesoría si el cliente ya expresó una necesidad concreta y corresponde pasar directo al catálogo, sin recomendaciones ni repreguntas.
- **Funciones:** `detectar_necesidad(mensaje)`, `pide_producto_para_necesidad(mensaje)`, `tiene_necesidad_concreta(mensaje)`, `historial_tiene_necesidad(historial)` y `expandir_necesidad(necesidad)`.
- **Sinónimos generales:** `SINONIMOS_NECESIDAD` agrupa necesidades equivalentes en un solo lugar (riñón/renal/cálculos/vías urinarias/ácido úrico/gota; vista/ojos/visión/visual; azúcar/glucosa/diabetes; estreñimiento/intestino; defensas/gripe/resfriado/inmunidad; hígado/hepático; articulaciones/rodilla/huesos; ansiedad/estrés/calma; retención de líquidos/edema/diurético; tos/garganta/bronquios). `expandir_necesidad` devuelve el grupo que corresponde al texto normalizado.
- **Cobertura:** raíces frecuentes (estrés, ansiedad, dormir, insomnio, dolor, inflamación, próstata, gastritis, tos, resfriado, cansancio, digestión, alergia, piel, etc.).
- **Solicitudes:** “qué tienen para X”, “algo para X”, “solo X”, “tengo X”, “me duele X”. Los mensajes con tratamiento/plan/protocolo/compra quedan excluidos para que sigan su flujo.

### [Core] `core/logs.py` — Logging y panel de depuración

- **Propósito:** trazar el recorrido de cada mensaje para pulir el chat: qué módulo entra, qué prompt y modelo actúan, qué decide la IA, cuánto tarda y dónde falla.
- **Destinos:** consola (Render) con formato `[hora] NIVEL módulo mensaje`, y un buffer circular en memoria (`deque`, últimas `LOGS_BUFFER` entradas, default 500) expuesto por `GET /api/logs`.
- **Módulos registrados:** `salus.app`, `salus.flujo`, `salus.saludo`, `salus.atencion`, `salus.asesoria`, `salus.producto`, `salus.extractor`, `salus.vendedor`, `salus.buscador`, `salus.turso`, `salus.tratamiento`, `salus.tratamiento.database`, `salus.venta`, `salus.venta.database`, `salus.historial`, `salus.historial.sintomas`, `salus.groq`.
- **Seguridad:** las API keys se enmascaran (`gsk_XXXXX…XXXX`); los textos se recortan a 160–200 caracteres; el buffer nunca se escribe a disco. `/api/logs` exige `?token=` o `X-Logs-Token` cuando `LOGS_TOKEN` está definido; sin la variable se mantiene abierto para desarrollo (ver §8).
- **Niveles:** `INFO` para el flujo normal (prompt, key, decisión, tiempos), `WARNING` para rotaciones de key o búsquedas sin resultados, `ERROR` para excepciones con traceback en consola.
- **Limpieza:** el botón **Limpiar** del panel llama a `POST /api/logs/clear`, que vacía el buffer del servidor (no solo la vista); la siguiente consulta ya devuelve vacío.
- **Variables:** `LOG_LEVEL` (default `INFO`), `LOGS_BUFFER` (default `500`).

### [Orquestador] `flujo.py` — Registro de fases y transiciones

- **Propósito:** Único lugar que conoce el mapa de fases. `app.py` le delega el despacho y **no necesita cambios** al agregar componentes.
- **Mapa `FASES`:** `saludo`, `atencion`, `asesoria`, `producto`, `tratamiento`, `venta` e `historial` → `responder` de cada componente.
- **`FASE_INICIAL = "saludo"`:** fase con la que arranca toda conversación nueva (y a la que se reinicia ante una fase desconocida).
- **`despachar(fase, mensaje, historial)`:** busca el componente y ejecuta `responder(mensaje, historial)`. Si la fase no existe, registra un `WARNING` y devuelve `("Sesión reiniciada. ¿En qué te puedo ayudar?", "saludo", [])`.
- **Guarda central de tratamiento:** tras responder, si se intenta **entrar** a `tratamiento` (`siguiente_fase == "tratamiento"` y la fase actual no es `tratamiento`):
  1. Si la fase actual no está en `ORIGENES_PERMITIDOS_A_TRATAMIENTO` (`("historial",)`), registra `WARNING`, bloquea la transición y devuelve `TRANSICION_A_HISTORIAL` con fase `historial` e historial vacío.
  2. Si el origen es `historial` pero `historial.intake_validado()` es falso, registra `WARNING`, bloquea la transición y devuelve `TRANSICION_INTAKE_INCOMPLETO` con fase `historial` e historial vacío.
  3. Si el origen es `historial` y el intake es válido, hace **handoff** y ejecuta `tratamiento.responder(mensaje, [])` en el mismo turno para presentar el plan. Evita el turno muerto en el que el bot decía «ya tengo tus datos» y esperaba otro mensaje. El `TRANSICION_TRATAMIENTO` de `historial` se descarta en ese caso.
  4. Si el componente devuelve `siguiente_fase="venta"` y la fase actual no es `venta`, hace **handoff** y ejecuta `venta.responder(mensaje, [])` para armar el carrito y mostrar el resumen en el mismo turno. Así «pon 2» o «continuar» del siguiente mensaje no se pierden.
  **Permanecer** en `tratamiento` (misma fase de origen y destino) sí está permitido: la fase devuelve el plan, repreguntas o transiciones, y la guarda no debe redirigirla. La regla "todo tratamiento pasa primero por un historial con datos mínimos" queda garantizada **estructuralmente**, sin depender de que el LLM clasifique bien ni de que el componente recuerde validar.
- **Contrato de componentes:** `responder(mensaje, historial) -> (respuesta, siguiente_fase, historial)`. Si un componente es `async`, debe documentarlo en su docstring (hoy todos son síncronos; `producto` envuelve una corrutina con `asyncio.run`).

### [Fase 0] `saludo/saludo.py` — Saludo inicial (LLM)

- **Propósito:** generar un saludo natural y distinto cada vez, con tono humano de una persona real de Nature's Green.
- **Firma:** `responder(mensaje_usuario, historial) → (saludo, "atencion", [])`.
- **Prompt (`PROMPT_SISTEMA_SALUDO`):** máximo 2 frases, cálido y natural; es **solo bienvenida**: no asume que el cliente busca un producto ni pregunta "¿qué producto buscas?"; ofrece ayuda abierta ("¿qué se le ofrece?", "¿en qué le podemos ayudar?", "¿qué necesita?"). Prohíbe presentarse como bot/IA y las fórmulas repetidas.
- **Variedad forzada:** en cada llamada se sortea un `enfoque` de la tupla `ENFOQUES` y se añade al prompt (p. ej. "sin pregunta", "con detalle cálido", "pregunta distinta a la habitual"); así la estructura no se repite entre conversaciones. El enfoque elegido queda registrado en los logs.
- **Parámetros:** `temperature=0.9` (favorece la variedad), sin `response_format` (texto libre).
- **Particularidad:** al ser la `FASE_INICIAL`, el primer mensaje del cliente solo da contexto al saludo y no se clasifica; siempre devuelve `historial = []` para que `atencion` arranque con su propio prompt de sistema.

### [Fase 3] `producto/producto.py` — Componente de productos

- **Propósito:** Conversar sobre productos manteniendo el contexto entre turnos.
- **Firma estándar:** `responder(mensaje_usuario, historial) → (respuesta, siguiente_fase, historial)`. **Nota (async):** la búsqueda real es la corrutina `ejecutar_busqueda_producto(mensaje, contexto, ultimo, presentacion)`, que devuelve `(respuesta, siguiente_fase, termino, necesidad, ofrecidos, resultado_estado)`, donde `resultado_estado` contiene `producto_actual` y `ofrecidos_recientes`; `responder` la ejecuta con `asyncio.run` porque el orquestador Flask es síncrono.
- **Estado interno (compacto):** en **todos** los turnos de producto, `responder` guarda un mensaje `system` marcado con `__salus_estado__` con `{producto_actual: {nombre, slug} | None, necesidad, presentacion, ofrecidos, ofrecidos_recientes}`. `ofrecidos` se acota a 6 nombres; `ofrecidos_recientes` guarda los **últimos 2 productos ofrecidos** como `{nombre, slug, presentacion}`. No guarda `termino` ni prompts de fase. Si el turno no elige producto, guarda `producto_actual: null` para no dejar el anterior pegado. El estado se reemplaza (un único marcador) y `core/sesion.compactar_historial` recorta el historial a los últimos turnos. Si el extractor falla (`fallo=True`), se reutiliza el producto/necesidad previos; si además el mensaje parece dato puntual, se activa `requiere_web`. Sin estado previo y con TPD, responde `MENSAJE_SIN_CUOTA`.
- **Producto vigente (`producto_actual`):** al cerrar el turno se elige el producto que el vendedor está recomendando, no la primera mención del texto. Prioridad: (1) el **enlace del catálogo** que aparece en la respuesta; (2) el producto objetivo resuelto por referencia o por término explícito; (3) una única mención; (4) si hay varias, el orden de relevancia de Turso. En preguntas de dato ("cómo se toma", "dosis", "contraindicaciones", "precio", "cada cuánto", "cuántas veces al día") se mantiene el producto sobre el que se respondió, no necesariamente el vigente anterior. El producto actual debe coincidir con la respuesta: si el vendedor habla de Strestop, el estado queda en Strestop.
- **Término explícito y referencias:** si el extractor devuelve un término (aunque no esté literal en el mensaje), ese término manda y R25 (presentación sobre el vigente) **solo** se evalúa cuando el extractor no devolvió término. Antes de buscar por necesidad, `producto.py` resuelve referencias a los dos últimos ofrecidos: "el gotero" / "el de gotas" → producto con presentación gotas; "el de cápsulas" → cápsulas; "el primero" / "el segundo"; "el otro". Si la referencia existe, se busca ese producto y se acota la respuesta a él para no mezclar nombres. En preguntas de dato o referencias, el vendedor recibe solo ese producto y sin el contexto de otros productos.
- **Sin descarte por necesidad:** se retiró la guardia que descartaba un término cuando ninguna ficha contenía la necesidad. El producto del que habla el cliente ya no se sustituye por una búsqueda por necesidad; la necesidad solo ordena los resultados.
- **Respaldo sin LLM:** si `generar_respuesta_vendedor` falla (p. ej. cuota TPD del modelo de diálogo agotada), `producto.py` responde con `_respuesta_sin_llm`, un texto determinista armado con los datos reales de Turso (un producto: nombre/marca/precio/enlace y, con `requiere_web`, el `como_tomar` literal; varios: hasta 4 opciones con precio y enlace; sin resultados: mensaje de no encontrado). El turno no se pierde y el estado se guarda para el siguiente mensaje.
- **Extractor omitido en seguimientos (dieta de tokens):** si existe estado previo y el mensaje es un seguimiento claro de dato o continuación ("cómo se toma", "a qué hora", "y bueno"…), se comprueba contra Turso si menciona otro producto (`menciona_producto`, consulta local sin LLM); si no lo menciona y no pide tratamiento ni compra (`_PALABRAS_NO_SEGUIMIENTO`), se usan el término/necesidad del estado y **no se llama al extractor** (~1,800 tokens menos por turno). Las comparaciones y recomendaciones ("cuál me recomiendas", "qué diferencia", "cuál me conviene", "es mejor") están excluidas del atajo (`_PATRONES_COMPARACION`): el extractor corre para poder cambiar de producto.
- **Pasos:**
  1. `extraer_termino(mensaje, contexto, producto_vigente, necesidad_vigente)` (`extractor.py`) → término, necesidad, intención, `requiere_web` y `busqueda`. El extractor recibe el último producto ofrecido y la necesidad vigente para no rescatar productos de turnos antiguos.
  2. `await buscar_producto(termino, necesidad, presentacion)` (`database.py`) contra Turso (hasta `LIMITE_PRODUCTOS` filas). Si no hay término pero el extractor propuso `busqueda`, prueba **todos** los términos **en paralelo** con `asyncio.gather`, consolida sin duplicados y ordena por relevancia, necesidad, stock y nombre; solo si ninguno devuelve filas repregunta. Si hay término explícito y presentación, se filtra por esa presentación; si el término no existe en ella, se busca por necesidad + presentación antes de devolver otro formato.
  2b. **Respaldo web:** si hay `TAVILY_API_KEY` y (`requiere_web` o Turso devolvió 0 filas), `buscar_en_web(consulta_web(termino, necesidad, mensaje), termino, nombre_db)` (`buscador.py`), donde `nombre_db` es el nombre del primer producto de Turso (si lo hay); `consulta_web` arma "término + necesidad + pregunta del cliente" (la pregunta aporta el contexto del dato, p. ej. "efervescente"; el filtro exacto usa el término y el nombre del catálogo). `producto.py` activa además `requiere_web` localmente para "cada cuánto", "cada cuántas horas" y "cuántas veces al día", aunque el extractor no lo marque.
  3. `generar_respuesta_vendedor(mensaje, termino, necesidad, resultados, contexto, resultados_web, requiere_web)` (`vendedor.py`).
- **Contexto:** `formatear_contexto(historial, HISTORIAL_TURNOS)` (`producto/contexto.py`) construye un transcript plano de los últimos N turnos para extractor y vendedor; así "y bueno?" o "y solo tienen ese?" se resuelven contra el producto del que se venía hablando. `responder` devuelve el historial actualizado con el intercambio del turno.
- **Búsqueda por necesidad:** si el cliente pide algo para un síntoma sin nombrar producto (p. ej. "tienen algo para el estrés"), el extractor devuelve `termino=""` y `busqueda=[...]` (valeriana, pasiflora, melatonina…). `producto.py` prueba **todos** los términos en Turso **en paralelo**, consolida sin duplicados y complementa con `buscar_por_necesidad` (sinónimos + descripción/para_que_sirve). El ranking por necesidad prioriza la frase original del cliente: nombre > frase original en ficha > sinónimos > stock/nombre. El vendedor recibe el conjunto y recomienda con datos reales del catálogo. Si el cliente pide una **presentación** (cápsulas, tabletas, gotas, jarabe, polvo, sobres, softgels, crema, aceite), se filtra por `nombre_producto` (para "gotas" también por `como_tomar`: pipeta/gotero y para "aceite" por `descripcion`); si no hay stock en esa presentación, se avisa ("no tengo cápsulas para eso con existencias") y se ofrece la mejor alternativa indicando su presentación. Si ya repreguntó una vez y sigue sin término, no repregunta de nuevo: ofrece la mejor coincidencia o dice que no hay opción. En un seguimiento que pide "otro producto", "otra opción" o "más barato", `buscar_por_necesidad` busca por la necesidad y **excluye los nombres ya ofrecidos** (`ofrecidos` del estado). **Small talk:** un saludo o "¿cómo estás?" con la conversación en curso responde breve ("Todo bien, gracias…") sin volver a saludar y retoma la necesidad vigente, sin llamar al extractor ni a Turso. **Sin término:** en vez de un texto fijo, `generar_repregunta(mensaje, contexto, necesidad)` produce con el LLM una repregunta natural usando la conversación (`temperature=0.3`). El prompt prohíbe **nombrar o recomendar productos, marcas, opciones, precios o propiedades**, prohíbe volver a saludar si la conversación está en curso y, si ya hay una necesidad, prohíbe pedir presentación o formato (p. ej. "¿jarabe o gotero?"): pide una familia/producto concreto o dice que no encontró una opción. Los **saludos o cortesías** ("hola", "gracias") se devuelven con calidez sin ofrecer productos. Si hace una pregunta, **la fase no cambia** (se queda en `producto`), evitando saltar de módulo tras preguntar. La ruta solo se alcanza cuando el extractor no logró término ni `busqueda` con resultados y no hay estado previo reutilizable (con estado previo se usa el fallback de término; con cuota diaria agotada se responde `MENSAJE_SIN_CUOTA` sin llamar al LLM).
- **Repregunta única:** el estado `__salus_estado__` guarda `repregunto`. Si el bot ya pidió una aclaración y el siguiente turno sigue sin término, no vuelve a preguntar: ofrece la mejor coincidencia por necesidad o dice claramente que no hay una opción en el catálogo. La búsqueda complementaria por necesidad (sinónimos + `descripcion`/`para_que_sirve`) se intenta antes de repreguntar.
- **Tratamiento explícito:** si el extractor devuelve `intencion="tratamiento"`, responde la constante `TRANSICION_HISTORIAL` y devuelve `"historial"` **sin buscar productos ni pasar por `tratamiento`**.
- **Siguiente fase:** `"producto"` normalmente; `"venta"` si el cliente quiere comprar; `"historial"` si pide un tratamiento (regla de negocio; `flujo.py` bloquea igualmente cualquier salto directo a `tratamiento`). Al salir de `producto` el historial se limpia.

### [Helper] `producto/contexto.py` — Contexto conversacional

- **Función:** `formatear_contexto(historial, turnos) → str` y `ultimos_mensajes_texto(historial, turnos) → list`. Devuelven los últimos `turnos*2` mensajes como transcript plano (`Cliente:` / `Bot:`), usando `core.sesion.compactar_historial`: ignoran prompts de fase y estado, y si un mensaje del asistente es el JSON interno de atención/asesoría, muestran solo `respuesta`.

### [Helper] `producto/extractor.py` — Término, necesidad, intención, requiere_web y búsqueda

- **Función:** `extraer_termino(mensaje, contexto="") → dict` con contrato JSON estricto:
  - `termino` — sustantivo principal en singular (p. ej. `"citrato de magnesio"`); `""` si no se identifica. **Sin dosis ni tamaños** ("600 mg", "2000 UI", "100 cápsulas") salvo que el cliente pregunte por esa presentación concreta ("¿el de 600 mg?", "¿la de 2000 UI?"). En comparaciones o elecciones entre variantes ya mostradas ("el de $20 vs el de $30", "el otro", "cuál me conviene") usa el **nombre común de la familia** (p. ej. `"magnesio glicinato"`) para que Turso devuelva todas las variantes; en recomendaciones ("¿cuál me recomendaría?") usa la categoría discutida en el contexto (p. ej. `"magnesio"`) aunque el mensaje no la repita.
  - `necesidad` — uso, síntoma o motivo mencionado (p. ej. `"estrés"`); `""` si no hay.
  - `intencion` — `"producto"` | `"tratamiento"` | `"venta"` (cualquier otro valor se normaliza a `"producto"`). `"tratamiento"` es **restrictiva**: solo si el cliente pide explícitamente un tratamiento/plan/protocolo (p. ej. "quiero un tratamiento para la próstata"); comparar o preguntar por productos ya mostrados ("cuál de los dos es mejor para dormir?", "y el de $30?") y mencionar síntomas son siempre `"producto"`; ante duda, `"producto"`.
  - `requiere_web` — `true` solo si el cliente pide un dato puntual de la ficha que no suele venir en la descripción: **dosis, contraindicaciones o modo de uso** (cómo se toma). `false` para presentación/formato, precio, disponibilidad, comparaciones, referencias o conversación general. Se normaliza desde `"true"`/`"1"`/`"sí"`.
  - `busqueda` — lista de 2 a 4 términos priorizados (familias o ingredientes: `"valeriana"`, `"pasiflora"`, `"melatonina"`…) que solo se llena cuando `termino=""` y el cliente **pide** algo para un síntoma/uso (p. ej. "tienen algo para el estrés"); se deja vacía en saludos, conversación, narración de síntomas sin petición y cuando la intención es `"tratamiento"`. Se normaliza desde array o string separado por comas/punto y coma, sin duplicados y con máximo 4 términos. `producto.py` la usa como fallback de búsqueda antes de repreguntar.
- **IA:** modelo `MODELO_EXTRACCION` (`GROQ_MODEL_EXTRACCION`, default `openai/gpt-oss-120b`, separado del diálogo para repartir el TPD de Groq), `temperature=0`, `response_format={"type": "json_object"}`. El prompt incluye ejemplos few-shot, reglas para resolver referencias ("ese", "el otro", "y bueno?") usando el contexto, la prohibición de meter síntomas dentro de `termino`, la regla de **copiar el nombre tal cual aparece en la conversación** (evita erratas como "vitamagnésio"/"vitamagensio" que el catálogo no encontraría) y las reglas de dosis/comparación/recomendación descritas arriba (con un ejemplo para cada caso). `busqueda` es solo una ayuda de búsqueda: no inventa marcas ni nombres comerciales.
- **Contrato de salida ampliado:** además de las 5 claves, devuelve `fallo` (True si ninguna llamada logró datos) y `limite_diario` (True si el 429 fue por TPD). `producto.py` usa `fallo` para reutilizar el último término/necesidad y `limite_diario` para no llamar al LLM sin cuota.
- **Reintento distinto + degradación segura:** si la llamada o el parseo fallan (p. ej. Groq responde 400 `json_validate_failed` con generación vacía en modo JSON estricto), hace **un segundo intento con el mismo contexto pero sin `response_format`**, y `_parsear_json` tolera cercas de markdown o texto alrededor. Si el primer fallo es un **429 por tokens/día (TPD)** no reintenta (helper `es_limite_diario`): la cuota no se recupera y solo se perdería tiempo. Si el reintento también falla, registra el error y devuelve el dict vacío con `fallo=True` **sin propagar la excepción** (antes llegaba un 500 y el turno quedaba sin respuesta); `producto.py` degrada al fallback de término o a la repregunta contextual. Así el fallo de Groq nunca tira el turno.

### [Helper] `producto/database.py` — Consulta a Turso

- **Función:** `async buscar_producto(termino) → list[dict]`.
- **Consulta SQL** (`CONSULTA_SQL`), con parámetros `%termino%` (filtro por nombre/descripción/marca y desempate de relevancia) y `LIMITE_PRODUCTOS` (default 6, configurable en `core/config.py`):

```sql
SELECT nombre_producto, marca, descripcion, precio1, slug,
       para_que_sirve, como_tomar, dosis, via_administracion,
       edad_recomendada, contraindicaciones, advertencias, recomendaciones,
       (stock > 0) AS disponible
FROM productos
WHERE (nombre_producto LIKE ? OR descripcion LIKE ? OR para_que_sirve LIKE ? OR marca LIKE ?)
ORDER BY
    CASE
        WHEN nombre_producto LIKE ? THEN 0
        WHEN marca LIKE ? THEN 1
        ELSE 2
    END,
    ((foto_url IS NOT NULL AND foto_url <> '')
   + (video_url IS NOT NULL AND video_url <> '')
   + (IFNULL(info_completada, 0) > 0)
   + (IFNULL(categoria_id, 0) > 0)
   + (IFNULL(star, 0) > 0 OR IFNULL(superstar, 0) > 0)) DESC
LIMIT ?
```

- **Conexión:** `libsql_client.create_client(url=TURSO_URL, auth_token=TURSO_TOKEN)` como context manager async (helper `_consultar`).
- **Acentos y espacios:** el término se normaliza (minúsculas, sin tildes, espacios simples: la DB usa `\u202f` y `\xa0`) y las columnas se comparan con una cadena de `REPLACE(...)` en SQL (Turso no trae `unaccent`) que ahora también **unifica `\u202f` y `\xa0` a espacio** (antes solo el término se normalizaba: `'magnesio glicinato 600 mg'` no encontraba `'Magnesio Glicinato 600\u202fmg'` y dependía de la pasada por palabras); así "vitamagnésio" encuentra "VITAMAGNESIO PLUS" y la presentación exacta se encuentra por frase completa.
- **Segunda pasada por palabras clave:** para términos con 2+ palabras significativas (≥ 3 letras, sin muletillas) se exige que TODAS aparezcan en nombre o marca; así "glicinato de magnesio" también devuelve "Magnesio Glicinato 600 mg" (mismas palabras en otro orden). Se fusiona con la frase exacta sin duplicar y no mira descripciones, para no diluir.
- **Reintento por erratas:** si la consulta exacta y la de palabras devuelven 0 filas, `_buscar_aproximado` trae hasta 50 candidatos por el prefijo (5 letras) de la palabra más larga del término y conserva los que superan `UMBRAL_APROXIMADO` (0.85) de similitud `difflib` contra nombre/marca; si ninguno supera el umbral, devuelve lista vacía (evita falsos positivos). Cubre erratas del extractor como "vitamagensio".
- **Chequeo de mención (`menciona_producto`):** consulta local (sin LLM) que devuelve True si alguna palabra significativa del mensaje (≥4 letras, sin muletillas de `_PALABRAS_IGNORADAS`) aparece en el nombre o la marca de un producto visible; usa `_consultar_crudo` (filas sin normalizar) y ante error de DB devuelve True (conservador: se usará el extractor). Lo usa `producto.py` para decidir si puede omitir el extractor en un seguimiento.
- **Normalización de filas:** cada fila se convierte en dict con claves `nombre`, `marca`, `descripcion`, `precio`, `enlace`, `para_que_sirve`, `como_tomar`, `dosis`, `via_administracion`, `edad_recomendada`, `contraindicaciones`, `advertencias`, `recomendaciones`, `disponible`.
- **Enlace:** se construye como `https://www.naturesgreenec.com/producto/{slug}` (o `None` si no hay slug).
- **Ranking:** (1) **relevancia** (coincidencia en `nombre_producto` > `marca` > `descripcion`), (2) **coincidencia de la necesidad** del cliente en `para_que_sirve` > `descripcion` (con `estrés oxidativo` penalizado para necesidades emocionales), (3) **stock > 0 primero** y (4) desempate estable por `nombre_producto`. Los campos de la tienda (`foto_url`, `video_url`, `info_completada`, `categoria_id`, `star`/`superstar`) **no** participan en el orden del chat.
- **Límites:** el chat consulta **todo el catálogo**, incluidos los productos ocultos (`oculto = 1`): el filtro `oculto = 0` se retiró a pedido del negocio para que el bot pueda recomendar productos que no se muestran en la tienda (p. ej. valeriana y "Nervios y Sustos"). La visibilidad de la tienda se controla aparte. `LIMIT ?` devuelve hasta `LIMITE_PRODUCTOS` coincidencias (default 6), ya ordenadas por relevancia+necesidad+stock+nombre. **Presentación:** si se pide, se añade un filtro por `nombre_producto` (cápsulas, tabletas, gotas, jarabe, polvo, sobres, softgels, crema, aceite); para "gotas" también se aceptan `como_tomar` con pipeta/gotero y para "aceite" se acepta la `descripcion` en español (así Cod Liver Oil se encuentra por «aceite de hígado»). **`buscar_por_necesidad(necesidad, excluir, presentacion)`** expande la necesidad con `core.necesidades.expandir_necesidad`, busca en `para_que_sirve`/`descripcion`, exige frase completa (y palabra completa en variantes cortas, evitando que «tos» coincida con «productos») y ordena con esta prioridad: **(1)** término original en `nombre_producto`; **(2)** frase original completa en `para_que_sirve`/`descripcion`; **(3)** sinónimos expandidos, solo para completar; **(4)** stock y nombre. Excluye los nombres ya ofrecidos.
- **Modo de prueba:** con `MODO_PRUEBA` activo, **todas** las consultas de productos (`buscar_producto` por frase, la pasada por palabras y `_buscar_aproximado`; `buscar_por_necesidad`; `menciona_producto`) añaden `AND p.id IN (?, …)` con los IDs de `PRUEBA_PRODUCTOS_IDS` como parámetros vinculados (nunca concatenados en el SQL). Los productos fuera de la lista no se devuelven ni se detectan como mención. Con el modo apagado las consultas se ejecutan igual que antes.

### [Helper] `producto/vendedor.py` — Respuesta de ventas conversacional

- **Función:** `generar_respuesta_vendedor(mensaje_usuario, termino, necesidad, resultados_db, contexto="", resultados_web=None, requiere_web=False, presentacion="", presentacion_no_disponible=False, medicos_extra=False) → str`.
- **Campos médicos por seguridad:** con `medicos_extra=True` (edad, dosis excesiva o medicamento mencionados) se envían `CAMPOS_MEDICOS` aunque `requiere_web` sea falso; el prompt añade reglas de seguridad por edad, dosis y medicamentos, y `_completar_seguridad` refuerza en código la edad recomendada, la dosis literal y las contraindicaciones/advertencias relacionadas.
- **Prompt (`PROMPT_VENDEDOR`):** conversacional y breve (2-4 frases), sin ficha, MAYÚSCULAS, markdown ni viñetas. Reglas clave:
  - **Pregunta antes de volcar opciones:** si el cliente solo nombra el producto (p. ej. "magnesio") sin tipo, formato ni marca, confirma que lo hay, agrupa los tipos o presentaciones que muestran los datos (p. ej. citrato, cloruro, glicinato; polvo, cápsulas, líquido) y pregunta cuál prefiere o para qué lo necesita; **si el cliente ya dijo para qué lo necesita, no repite esa pregunta**: recomienda la variante que mejor encaje con los datos (p. ej. para dormir, el glicinato). No lidera con productos que solo mencionan el término (multivitamínico, colágeno) cuando hay productos cuyo nombre coincide. Si pide ver las opciones ("¿cuáles tienen?"), las lista breve (nombre, presentación, precio, enlace; máximo 3-4).
  - **Respeta la preferencia**: si la marca/formato pedido está en los datos, lo confirma con precio y enlace ANTES de cualquier alternativa — incluso si pregunta en negativo ("¿no tienen de X?"). Si no está, lo dice y ofrece la más parecida.
  - Al comparar, **menciona precio y enlace de cada producto** que nombre; el precio ya viene formateado con `$` desde `database.py`. En respuestas de un dato puntual (cómo se toma, dosis, presentación, unidades) no repite precio ni enlace si ya se dieron antes en la conversación.
  - Cita `descripcion`/`para_que_sirve` sin cambiar palabras; usa la presentación (tamaño, formato) si está en los datos.
  - Si `marca` viene sucia (POLVO, CAPS, EXCLUSIVO, TV, tamaños…), no la presenta como marca.
  - No menciona dosis, cantidades, frecuencia ni modos de uso **por iniciativa propia**; solo los cita si el cliente los pide explícitamente (`requiere_web`), y en ese caso recibe los campos `como_tomar`, `dosis`, `via_administracion`, `edad_recomendada`, `contraindicaciones` y `advertencias` de la ficha: reproduce **literalmente** el modo de uso/dosis para el producto exacto (sin mezclar, sumar ni recalcular) y menciona también, de forma breve y literal, las contraindicaciones, advertencias y edad recomendada cuando existan. Si el cliente **repregunta** sobre el mismo tema ("¿a qué hora?", "¿cuándo?", "¿cada cuánto?", "¿antes o después de comer?"), retoma lo que ya dijo —repite dosis y modo de la ficha— y recién añade el dato nuevo, sin responder un dato aislado que parezca olvidar lo anterior. La ficha del catálogo manda; la web solo complementa lo que la ficha no diga (p. ej. el momento del día), presentado como recomendación general si viene de una fuente no oficial, sin contradecirla ni sustituirla.
  - **Seguridad obligatoria (edad/dosis/medicamentos):** si el cliente menciona una edad, compara con `edad_recomendada` y advierte si no corresponde; si pide más de la dosis, no la aprueba y cita literalmente la dosis/modo de la ficha; si menciona un medicamento, cita las `contraindicaciones`/`advertencias` relacionadas y recomienda consultar. En esos casos `medicos_extra=True` envía los campos médicos aunque no se haya pedido un dato puntual.
  - **Sin flexibilidad inventada:** no confirma con un simple "sí/no" un modo de uso que la ficha no respalde (p. ej. "¿me tomo las dos antes de dormir?") ni agrega horarios, comidas concretas o repartos aunque parezcan compatibles; si la ficha dice "con una comida" y preguntan "¿mañana o después del almuerzo?", responde solo lo que la ficha indica y que no especifica más.
  - **Consistencia:** nunca contradice ni cambia un dato ya dado en la conversación (dosis, frecuencia, horario, precio); si la información nueva o la web ofrece otra cifra, mantiene lo dicho o da un rango único compatible. El momento del día que no está en la ficha se presenta como recomendación general y **separado** de la indicación de la ficha, sin fusionarlos (caso real: decía "30 a 60 min" y luego "1 o 2 h").
  - No promete acciones inexistentes (carrito, reservar, enviar) y varía el cierre (sin repetir "¿Te gustaría…?").
  - Con lista vacía: lo dice y pregunta qué busca. `temperature=0.3`.
  - **Respaldo web:** si el catálogo no alcanza, recibe fragmentos de Tavily (`resultados_web`) y los usa **solo** como verificación interna para el dato puntual que pidió el cliente (p. ej. presentación, cómo se toma o cuántas unidades trae el envase), verificando que hablen del **producto exacto** y priorizando la ficha de naturesgreenec.com; los fragmentos **jamás se citan, mencionan ni enlazan** en la respuesta. Si no confirman el dato, lo dice sin inventar. La web puede confirmar el **modo de uso** del producto exacto (así responde "cómo se toma" cuando Turso no trae el campo), pero no sirve para recomendar productos fuera del catálogo ni para indicaciones médicas, contraindicaciones o advertencias.
  - **Enlaces solo de la tienda (regla dura):** prohibido citar o enlazar cualquier sitio que no sea el catálogo (marca, competencia, otras tiendas), ni sus precios, disponibilidad o contenido; si la variante pedida no está en el catálogo, lo dice y ofrece la más parecida sin mencionar que la marca sí la tiene. Además del prompt, `_filtrar_enlaces` elimina en código cualquier URL que no sea `naturesgreenec.com` (descarta la oración completa si solo contiene URLs externas; si el filtrado deja la respuesta vacía, responde con datos del catálogo) y registra un `WARNING`.
  - **Presentación no deducible:** regla dura del prompt: si preguntan presentación/formato (efervescente, polvo, tableta, cápsula, sobre, líquido, cómo se consume) y no está **textualmente** en los datos del catálogo ni en la web, responde que no tiene ese detalle confirmado. Está prohibido **afirmar o negar** por deducción ("no es efervescente porque venga en sobres", "se disuelve en agua porque es lo habitual") y reforzar suposiciones previas de la conversación (caso real: Triple C Advance es polvo efervescente en sobres y el modelo afirmaba "tabletas sólidas" o "no son efervescentes"). Cuando no hay fragmentos web, el prompt recibe el texto "(sin resultados: la búsqueda web no encontró información confirmada)" en lugar de `[]`.
  - **Stock activo:** `disponible` viaja al vendedor (`CAMPOS_VENDEDOR`); si es `false`, el prompt obliga a no presentarlo como disponible y a ofrecer una alternativa con stock. Si todas las opciones están agotadas, lo dice sin prometer disponibilidad.
- **Estilo y claims:** `_normalizar_respuesta` quita markdown, elimina promesas de carrito/reserva/envío, capitaliza **cada oración**, respeta el nombre exacto del catálogo (p. ej. "Strestop Gotas 60 ml") y neutraliza la respuesta cuando **todas** las fichas son genéricas o cuando la necesidad mencionada no aparece en ninguna ficha. Si la respuesta lidera con un producto de ficha genérica y hay alternativas específicas, responde con una específica usando solo nombre, precio y enlace. **Presentación:** si el cliente pidió una y no hay stock en ella, antepone "No tengo {presentación} para eso con existencias" y ofrece la alternativa indicando su presentación; nunca cambia de presentación sin avisar.
- **Brevedad (solo prompt) y topes duros:** el prompt limita a **2 oraciones cortas (~250 caracteres sin contar el enlace)** y a un solo producto; ya **no** hay validador de oraciones/caracteres ni regeneración. La respuesta del LLM se conserva: solo se filtran enlaces externos, se normaliza estilo y se aplican topes duros. En preguntas de dato (cómo se toma, precio, dosis, contraindicaciones), si la respuesta no contiene el dato literal de la ficha, `_completar_dato` lo añade al final sin reemplazar ni acortar lo que dijo el modelo. El stock y los datos médicos siguen siendo reglas duras del prompt; los enlaces externos se eliminan en código.
- **Datos:** recibe hasta `LIMITE_PRODUCTOS` resultados reales de Turso (default 6), pero con una **vista reducida** (`CAMPOS_VENDEDOR`: nombre, marca, descripción, para qué sirve, precio, enlace y `disponible`) y, opcionalmente, hasta `WEB_MAX_RESULTADOS` fragmentos web del `buscador`. `descripcion` y `para_que_sirve` se **recortan a 200 caracteres** con `…` antes de enviarse (dieta de tokens; el log del vendedor indica `recortados=N`). Cuando `requiere_web` es `True`, la vista añade `como_tomar`, `dosis`, `via_administracion`, `edad_recomendada`, `contraindicaciones` y `advertencias` para citarlos literalmente al explicar el modo de uso. Solo `recomendaciones` (estilo de vida) queda fuera siempre.

### [Helper] `producto/buscador.py` — Respaldo web (Tavily)

- **Función:** `buscar_en_web(consulta, termino="", nombre_producto="") → list[dict]` con `[{"titulo", "url", "contenido"}]`.
- **Cuándo se invoca:** solo si hay `TAVILY_API_KEY` y `producto.py` detecta que la DB no alcanza: el extractor marcó `requiere_web` (dato puntual) o Turso devolvió 0 filas (antes del reintento por erratas no aplica: ver flujo en `producto.py`).
- **API:** `POST https://api.tavily.com/search` con `httpx` (timeout 8 s), `search_depth="basic"`, sin respuesta generada por Tavily. Se piden `WEB_MAX_RESULTADOS + 2` resultados (mismo crédito) y se recorta a `WEB_MAX_RESULTADOS` **después** de filtrar: la ficha oficial no siempre viene en el top.
- **Filtro de producto exacto (`_es_producto_exacto`):** acepta el resultado si contiene **todas** las palabras significativas del término (≥ 3 letras, sin tildes) **o**, como alternativa, las 3 primeras palabras del nombre del producto en el catálogo (`nombre_producto`). Esa alternativa cubre fichas oficiales que no repiten el término completo (p. ej. la misma ficha devuelta en otro idioma: "ENVELOPES / 10 sachets" sin "vitamina 1000"). Los parecidos se descartan antes de llegar al vendedor.
- **Caché en memoria:** clave `termino|nombre_producto|consulta`, TTL `WEB_CACHE_TTL` (default 6 h) y poda al superar `WEB_CACHE_MAX` entradas (default 200); las consultas repetidas no gastan créditos.
- **Errores:** si falta la key, Tavily falla o expira el timeout, registra `WARNING` y devuelve lista vacía; la conversación continúa con los datos de Turso (el error nunca llega al cliente).

### ~~[Helper] `producto/groq_cliente.py`~~ (unificado)

> [!NOTE]
> Este helper fue eliminado: todas las fases usan el `core/groq_cliente.py`. La fase producto pasa `temperature=0` explícitamente (es factual, no conversacional).

### [Fase 4] `tratamiento/tratamiento.py` — Tratamiento

- **Propósito:** a partir del historial clínico validado, buscar enfermedades compatibles, sus protocolos y productos, aplicar el filtro de seguridad y presentar una orientación con precauciones, CIE-10 y aviso profesional. No usa LLM: es determinista y no gasta cuota de Groq.
- **Firma:** `responder(mensaje_usuario, historial) → (respuesta, siguiente_fase, historial)`. La búsqueda real es la corrutina `_construir(datos, grave)`; `responder` la ejecuta con `asyncio.run` porque el orquestador Flask es síncrono. Devuelve `historial=[]` para no duplicar datos de salud en la cookie.
- **Entrada:** primero exige `historial.intake_validado()` (síntomas, edad y medicamentos en `session['historial_clinico']`). Si no se cumple, responde `MENSAJE_SIN_DATOS` y vuelve a `historial`; además, la guarda central de `flujo.py` ya bloquea cualquier entrada directa. Los datos clínicos se leen de la sesión y nunca se escriben en Turso.
- **Búsqueda de enfermedades (`tratamiento/database.py`):** usa `enf_enfermedad_sintoma` + `enf_sintomas` con los `id` de los síntomas reconocidos en el historial. Agrupa por enfermedad y ordena por `SUM(enf_sintomas.peso)` y número de coincidencias; toma como máximo 3 (`MAX_ENFERMEDADES`). Incluye `codigo_cie10` si existe (columna agregada por `migracion_cie10.py`); si la migración no se ejecutó, hace una consulta de respaldo sin esa columna.
- **Tratamientos y productos:** por cada enfermedad trae todos sus `tratamientos` (`nombre`, `descripcion`, `tipo`, `duracion_dias`) y sus filas de `tratamiento_productos` (`dosis`, `frecuencia`, `duracion_dias`, `orden`) unidas a `productos` (`nombre_producto`, `marca`, `precio1`, `slug`, `stock`, `oculto`, `edad_recomendada`, `contraindicaciones`, `advertencias`). Los productos se muestran en el orden de `tratamiento_productos.orden`.
- **Filtro de disponibilidad (`FILTRAR_DISPONIBILIDAD = False`):** desactivado por defecto. Si se activa, solo conserva productos con `oculto = 0` y `stock > 0`; los tratamientos que quedan sin productos se omiten. Con el filtro desactivado se muestran también los productos ocultos/agotados (los agotados se marcan como «sin stock»). **La seguridad no depende de esta constante.**
- **Filtro de seguridad (SIEMPRE activo):** `tratamiento/seguridad.py` evalúa cada producto contra el historial:
  - **Edad:** interpreta `edad_recomendada` («mayores de X», «a partir de X», «adultos», «hasta X», «menores de X» según el contexto) y descarta si la edad del cliente queda fuera.
  - **Embarazo/lactancia:** si el historial indica «sí», busca menciones en `contraindicaciones`/`advertencias`. Una prohibición explícita («no usar», «evitar», «contraindicado»…) descarta; una mención con «consultar» genera advertencia.
  - **Enfermedades:** compara las condiciones del historial con `contraindicaciones` (descarte) y `advertencias` (advertencia o descarte si hay prohibición explícita), con sinónimos frecuentes (`hígado`↔`hepático`, `riñón`↔`renal`, etc.).
  - **Medicamentos:** mapea fármacos y clases (`warfarina`↔`anticoagulantes`, `losartán`↔`antihipertensivos`, `metformina`↔`diabetes`…) y aplica el mismo criterio. Si hay medicamentos y la ficha pide consultar por tratamiento farmacológico, añade advertencia.
  - **Alergias:** si un alérgeno del historial aparece en `contraindicaciones`/`advertencias`, descarta; las menciones genéricas de hipersensibilidad generan advertencia.
  - El resultado es `{permitido, motivos, advertencias}`. Los productos descartados no se muestran; los permitidos con advertencia se muestran con `⚠️` y el plan indica cuántos se omitieron por seguridad.
- **Señales de gravedad:** `hay_senales_gravedad(datos)` busca patrones de alarma en los síntomas reconocidos y el texto libre (dolor en el pecho, dificultad para respirar, sangrado, pérdida de conciencia, convulsiones, fiebre alta, dolor abdominal intenso, rigidez de nuca, etc.). Si hay una señal, el plan recomienda valoración médica urgente y **no consulta ni propone productos**; si hay enfermedades compatibles, muestra solo sus precauciones.
- **Presentación:** siempre incluye, por cada enfermedad, el nombre, `(CIE-10: código)` si existe, todas las `enf_enfermedad_precaucion` (o «no hay precauciones registradas») y los protocolos con sus productos, dosis, frecuencia, duración, precio y enlace. Al final, siempre: `⚠️ SALUS orienta y no reemplaza la valoración de un profesional de salud.`
- **Sin coincidencias o sin productos seguros:** responde que no encontró una enfermedad compatible o que no hay productos seguros, recomienda acudir a un profesional y no propone productos. Si hay enfermedades compatibles, muestra igualmente sus precauciones y CIE-10.
- **Estado de sesión (`session['tratamiento_actual']`):** `{v, firma, presentado}`. `firma` es un hash SHA-256 corto de los datos clínicos relevantes (no se guardan valores); si el historial cambia, la firma cambia y se vuelve a presentar el plan. `presentado` evita vender antes de mostrar las opciones. No contiene datos de salud legibles.
- **Transiciones:** a `venta` si el cliente acepta (`sí`, `lo quiero`, `comprar`, `pagar`…) después de ver el plan y hay productos seguros; antes de salir deja `session['venta_seed']` con los `producto_id` seguros del plan (`modo="nuevo"`). A `producto` si pregunta por un producto concreto (nombre, ordinal «el primero», «el de gotas», «precio», «cómo se toma»…). El handoff a producto se resuelve en el mismo turno con `producto.responder`, devolviendo solo su respuesta y reescribiendo la consulta con el nombre del producto **sin el contexto clínico**, para no arrastrar datos de salud a los logs de producto. Ante cualquier otra frase repregunta brevemente o cierra.
- **Privacidad y errores:** no registra nombres de enfermedades, síntomas, edades, medicamentos ni alergias; solo conteos (`enfermedades`, `productos`, `descartados`) y la fase del handoff. `app.py` omite mensaje y respuesta en los logs cuando la fase es `historial` o `tratamiento`. Si Turso falla, responde `MENSAJE_ERROR` con recomendación profesional y no propone productos.

### [Helper] `tratamiento/database.py` — Consultas de tratamiento

- **Funciones:** `buscar_enfermedades(sintoma_ids, limite=3)`, `buscar_tratamientos(enfermedad_ids)` y `buscar_precauciones(enfermedad_ids)`. Todas son `async` y usan `libsql_client` con `TURSO_URL`/`TURSO_TOKEN`.
- **Solo lectura:** no crea ni modifica tablas; el único cambio de esquema es la migración de `codigo_cie10`.
- **Consulta de enfermedades:** `JOIN enf_enfermedad_sintoma` + `enf_sintomas`, `SUM(s.peso)` como `puntuacion`, `COUNT(*)` como `coincidencias`, `GROUP_CONCAT` de síntomas, orden por puntuación/coincidencias/nombre y `LIMIT ?`. Devuelve `[{id, nombre, descripcion, codigo_cie10, puntuacion, coincidencias, sintomas}]`.
- **Consulta de tratamientos:** `tratamientos LEFT JOIN tratamiento_productos LEFT JOIN productos`, ordenada por enfermedad, tratamiento y `COALESCE(tp.orden, 9999)`. Devuelve `{enfermedad_id: [{id, nombre, descripcion, tipo, duracion_dias, productos: [...]}]}`. Cada producto incluye los campos de seguridad y los de `tratamiento_productos` (`dosis`, `frecuencia`, `duracion_dias`, `orden`).
- **Precauciones:** `SELECT enfermedad_id, precaucion FROM enf_enfermedad_precaucion WHERE enfermedad_id IN (...)`; devuelve `{enfermedad_id: [textos]}`.
- **Respaldo sin CIE-10:** si `codigo_cie10` aún no existe, reintenta con la variante del SQL sin esa columna y registra un `WARNING` para que se ejecute la migración.
- **Modo de prueba:** con `MODO_PRUEBA` activo, `buscar_enfermedades` añade `AND e.id IN (?, …)` con `PRUEBA_ENFERMEDADES_IDS` (solo se consideran esas enfermedades) y `buscar_tratamientos` limita los productos del `LEFT JOIN` con `AND p.id IN (?, …)` usando `PRUEBA_PRODUCTOS_IDS`. El reconocimiento de síntomas de `historial/sintomas.py` **no** se filtra: sigue leyendo todo `enf_sintomas` para reconocer el texto libre. Si el filtro deja sin enfermedades compatibles, se mantiene la respuesta existente («No encontré una enfermedad compatible…» + recomendación de un profesional).

### [Helper] `tratamiento/seguridad.py` — Filtro de seguridad

- **Funciones públicas:** `evaluar_producto(producto, datos) → {permitido, motivos, advertencias}` y `hay_senales_gravedad(datos) → list[str]`.
- **Sin LLM y sin base de datos:** normaliza el texto (minúsculas, sin tildes, sin puntuación), separa cláusulas y compara contra listas de sinónimos/clases. Es determinista y fácil de testear.
- **Criterio conservador:** `contraindicaciones` + coincidencia con el historial = descarte; `advertencias` + coincidencia = advertencia, salvo prohibición explícita. La edad fuera de rango siempre descarta.
- **Cobertura:** edad, embarazo/lactancia, enfermedades (con sinónimos), medicamentos (con clases) y alergias. Los textos de los motivos son genéricos y no exponen datos clínicos en logs (solo se muestran al cliente en la respuesta).

### [Fase 5] `venta/venta.py` — Venta

- **Propósito:** convertir en pedido los productos que vienen de `tratamiento` (plan aceptado) o de `producto` (producto elegido). Replica el checkout web de la tienda: resumen, ajuste de cantidades, datos del cliente, factura `NG...` + PIN y enlace de WhatsApp.
- **Entradas:** `tratamiento` deja `session['venta_seed']` con `modo="nuevo"` y los `producto_id` seguros del plan; `producto` deja una semilla con `nombre`/`slug` del producto elegido. Si el cliente pidió agregar algo más desde `venta`, la semilla usa `modo="agregar"` y se suma al carrito existente.
- **Carrito:** en la primera llamada se consume la semilla, se consultan `productos` + `producto_categoria` (promos con `MIN`) y se arma el resumen. El cliente puede:
  - cambiar cantidades: «pon 3 en el 1», «agrega 1 de [producto]», «baja 1 del 2»;
  - quitar: «quita el 2», «quita [producto]»;
  - continuar: «continuar»/«listo»/«sí» para pasar a nombre y teléfono;
  - agregar un producto nuevo: «agrega/añade/suma también X» y «quiero también X» se reconocen como intención de agregar y hacen handoff a producto conservando el carrito.
  El parser entiende números de ítem, ordinales («el primero») y nombres de producto. Si hay ambigüedad, pregunta de cuál producto.
- **Datos del cliente:** pide nombre completo y teléfono uno por uno. Valida nombre (2-80 caracteres, sin dígitos) y teléfono (7-15 dígitos, admite +, espacios y guiones). Se guardan en la sesión y se incluyen en el mensaje de WhatsApp; no se escriben en `clientes` (la tienda crea un cliente anónimo) ni en `notas`.
- **Confirmación:** con nombre, teléfono y confirmación explícita, llama a `venta/database.confirmar_pedido` en un único `db.batch` transaccional. Si Turso falla o el batch revierte, no muestra PIN ni URL y pide «reintentar»; el carrito y los datos quedan intactos.
- **Respuesta exitosa:** muestra `✅ Pedido registrado`, el N° de factura (`NGAAAAMMDDNNNNN`), la clave de 4 dígitos y el enlace de WhatsApp con el mensaje prellenado. Recuerda que si no se envía el mensaje, el pedido no será atendido.
- **Transiciones:** `atencion` al confirmar o cancelar; `producto` si el cliente quiere agregar algo más (conserva el carrito y marca `venta_agregando`). `POST /api/reset` limpia todo.
- **Privacidad:** la factura, los ítems y las notas no contienen datos de salud; el mensaje de WhatsApp solo lleva productos, cantidades, precios, nombre/teléfono e ID/PIN. `app.py` omite los logs de mensaje/respuesta en la fase `venta` (y en handoffs desde ella).
- **Disponibilidad:** respeta `FILTRAR_DISPONIBILIDAD` de `tratamiento`. Con `False` (default) incluye productos ocultos/agotados y los marca «sin stock», pero permite confirmar; con `True` los omite del carrito y avisa cuántos quitó.

### [Helper] `venta/preparacion.py` — Semilla del carrito

- **Funciones:** `preparar_venta(items, modo=None)`, `marcar_agregando()`, `consumir_seed()` y `limpiar_semilla()`.
- **Contrato:** `items` solo contiene referencias de producto (`producto_id`, `slug` o `nombre`) y `cantidad`; nunca datos clínicos. `modo="nuevo"` reemplaza el carrito; `"agregar"` lo suma; `None` usa `"agregar"` si `venta` marcó la bandera `venta_agregando`, si no `"nuevo"`.
- **Uso:** `tratamiento` y `producto` llaman a `preparar_venta` antes de devolver `siguiente_fase="venta"`. `venta` consume la semilla en su primera llamada.

### [Helper] `venta/precios.py` — Precios y promociones

- **Función:** `calcular_item(precio1, cantidad, tipo_promo, valor_promo) → {precio_original, precio_unitario, subtotal, tipo_promo, valor_promo, promo}`.
- **Reglas (idénticas a `carrito/carrito.js`):**
  - `2x1` con `valor_promo > 0`: cada par cuesta `valor_promo`; la unidad impar paga `precio1`. Sin valor/0: clásico (lleva 2, paga 1). `precio_unitario` congelado = `precio1`.
  - `descuento_pct`: `precio1 - precio1 * valor / 100` (0..100%).
  - `descuento_fijo`: `max(0, precio1 - valor)`.
  - `precio_especial`: `valor` si es > 0; si no, `precio1`.
  - Tipo desconocido, valor nulo/NaN o valor negativo en descuentos: precio original.
- **Redondeo:** precios y subtotales a 2 decimales; el subtotal de la factura es la suma de los subtotales con promo y el descuento es `subtotal_original - total`.

### [Helper] `venta/database.py` — Productos/promos y registro del pedido

- **Funciones:** `cargar_productos(items)`, `confirmar_pedido(...)`, `_prefijo_factura(fecha)` y `_contar_facturas(prefijo)`.
- **Carga de carrito:** resuelve IDs/slugs/nombres de la semilla (`SELECT`), carga `productos` y resuelve la promo por producto con dos subconsultas `MIN(pc.tipo_promo)`/`MIN(pc.valor_promo)` sobre `producto_categoria` (misma regla que inicio/categoría/buscar/producto/carrito de la tienda). Agrupa cantidades si el mismo producto viene repetido.
- **Modo de prueba:** con `MODO_PRUEBA` activo, las consultas de resolución y detalle añaden `AND p.id IN (?, …)` con `PRUEBA_PRODUCTOS_IDS` como parámetros. Además, `cargar_productos` descarta cualquier producto que llegue fuera de la lista (por ID o desde el detalle) y registra un `WARNING`; el carrito continúa solo con los productos permitidos.
- **Registro (una transacción):** `confirmar_pedido` calcula el ID con el prefijo `NGAAAAMMDD` usando la fecha de Ecuador (UTC-5, igual que el navegador de la tienda) y `COUNT(*)` de facturas del día + 1 (misma lógica de `generarFacturaId` de la tienda), y ejecuta un **único `db.batch`** con:
  1. `INSERT INTO clientes (nombre, telefono, email, direccion) VALUES ('Cliente Web (Sin Registro)', 'web_' || abs(random()), '', '')`.
  2. `INSERT INTO facturas (id, cliente_id, usuario_id, afiliado_id, estado, subtotal, descuento, total, clave_pedido)` con `cliente_id = last_insert_rowid()`, `usuario_id = NULL`, `estado = 'solicitado'`, `afiliado_id` de la sesión (o NULL) y el PIN de 4 dígitos.
  3. Un `INSERT INTO factura_items` por producto con `cantidad`, `precio_unitario` congelado y `subtotal`.
  `libsql_client.db.batch` envuelve las sentencias en `BEGIN` + `COMMIT` condicional + `ROLLBACK` automático si falla; por eso no quedan clientes/facturas a medias. Usa `TURSO_TOKEN_ESCRITURA` (o el fallback `TURSO_TOKEN`).
- **ID y PIN:** secuencia `NG + AAAAMMDD + NNNNN`; PIN `1000-9999` generado con `secrets` en `venta.py` y guardado como texto en `clave_pedido`.
- **Afiliado:** lee `session['afiliado_id']` o `session['ng_afiliado']` (`codigo` + `expira` vigente) y lo inserta como `afiliado_id`; si no es válido, NULL.
- **Solo escrituras permitidas:** `INSERT` en `clientes`, `facturas` y `factura_items`; el resto son `SELECT`. No se escriben datos de salud en la factura ni en `notas`.

### [Helper] `venta/whatsapp.py` — Mensaje y enlace de WhatsApp

- **Constantes (copiadas del checkout de la tienda):** `WHATSAPP_NUMERO = "593963379526"` y `WHATSAPP_BASE = "https://api.whatsapp.com/send/"`.
- **`construir_mensaje(...)`:** mismo formato del carrito (`🌿 ¡Hola Nature's Green!`, `Quiero confirmar mi pedido`, N° de pedido, `🔑 Clave de verificación: *PIN*`, productos con `x{cantidad} — $subtotal`, subtotal/descuento/total). Agrega `👤 Cliente` y `📞 Teléfono` porque SALUS los pide.
- **`construir_url(...)`:** `https://api.whatsapp.com/send/?phone=593963379526&text=...&type=phone_number&app_absent=0`, con `quote` equivalente a `encodeURIComponent`.

### [Fase 6] `historial/historial.py` — Historial clínico

- **Propósito:** recopilar los antecedentes clínicos mínimos antes de un tratamiento y permitir consultar el historial guardado en la sesión. Es la **única fase autorizada a derivar a `tratamiento`** y lo hace solo con el intake validado (la guarda central de `flujo.py` lo verifica de nuevo).
- **Firma:** `responder(mensaje_usuario, historial) → (respuesta, siguiente_fase, historial)`. Internamente es síncrona (no hay LLM): el parser es local y determinista. Devuelve **siempre `historial=[]`** para no duplicar datos de salud en el historial conversacional; el estado clínico vive en `session['historial_clinico']`.
- **Dos modos (persistidos en `estado['modo']`):**
  - `"consulta"`: muestra el resumen de los siete campos con `_resumen()` y avisa que los datos están solo en la sesión. Si no hay datos, explica que todavía no hay historial y arranca el intake. Si el cliente pide un tratamiento y los mínimos están completos, pasa a `tratamiento`; si faltan, pasa a recopilación y pregunta el siguiente campo. También acepta «continuar»/«sí» para iniciar o completar el intake.
  - `"recopilacion"`: intake guiado. Si durante el intake el cliente pide ver su historial, muestra el resumen parcial y retoma la pregunta pendiente sin perder el hilo.
- **Intake (uno por uno, en este orden):** `sintomas → desde_cuando → edad → embarazo_lactancia → enfermedades → medicamentos → alergias`. Cada turno aplica la respuesta **solo al campo que se preguntó** (`estado['preguntado']`); así el mensaje de entrada («quiero un tratamiento») no se confunde con un síntoma ni con una duración. Las preguntas tienen una versión inicial y otra de repetición (`PREGUNTAS`); la repetición se usa cuando el campo sigue faltando tras la respuesta.
- **Extracción local:**
  - Síntomas: se reconocen en **todos** los turnos contra Turso (ver helper `historial/sintomas.py`); si la tabla reconoce el síntoma, se guarda `{id, nombre}` y no se duplica el mensaje completo. Si no lo reconoce, se conserva el texto en `sintomas_texto` (recortado a 240 caracteres).
  - `desde_cuando`: patrones «desde hace 3 días», «hace 2 semanas», «ayer», «toda la vida», etc. «35 años» se interpreta como edad, no como duración, salvo que venga con «hace»/«desde».
  - `edad`: número de 1 a 120; acepta «35», «tengo 35» o «35 años».
  - `embarazo_lactancia`: normaliza «sí», «no», «no aplica» y «no indicó».
  - `enfermedades`, `medicamentos`, `alergias`: negaciones («ninguna», «no tomo nada») se normalizan; «no sé» en campos opcionales se guarda como «no indicó» y permite avanzar. En **medicamentos** (mínimo) «no sé» **no** avanza: se vuelve a preguntar.
- **Validación mínima:** `_datos_minimos_completos()` exige síntomas (reconocidos o texto), edad válida (1-120) y medicamentos no vacíos. Si falta alguno, `_siguiente_campo()` lo vuelve a poner como pendiente y la respuesta repite la pregunta. Los campos opcionales se recorren igualmente; el intake termina cuando los siete están cubiertos. Si el cliente pide continuar («listo», «continuar», «dame el tratamiento») y los mínimos ya están cubiertos, se pasa a `tratamiento` sin esperar los opcionales; la pregunta de alergias (última) ofrece «listo» para ese cierre.
- **Estado de sesión (`session['historial_clinico']`, clave propia):**
  ```json
  {
    "v": 1,
    "modo": "consulta | recopilacion",
    "preguntado": "sintomas",
    "completado": false,
    "datos": {
      "sintomas": [{"id": 42, "nombre": "dolor de cabeza"}],
      "sintomas_texto": "…",
      "desde_cuando": "hace 3 días",
      "edad": 35,
      "embarazo_lactancia": "no",
      "enfermedades": "ninguna",
      "medicamentos": "ninguno",
      "alergias": "ninguna"
    }
  }
  ```
  Cada campo se recorta a `MAX_CARACTERES_CAMPO = 240` y los síntomas a `MAX_SINTOMAS = 8`. La cookie completa con el historial clínico se mantiene por debajo de 4 KB (test `test_cookie_con_historial_clinico_menor_4kb`).
- **Privacidad (LOPDP):** los datos clínicos se guardan **solo** en la sesión de Flask; nunca se escriben en Turso ni en otro almacenamiento. Las tablas `enf_sintomas`/`enf_sintoma_alias` solo se consultan con `SELECT`. Los logs no incluyen valores clínicos: solo modo, campo, si se repitió la pregunta y el número de síntomas reconocidos. La cookie está **firmada, no cifrada**: el cliente puede leer su contenido; por eso se guarda lo mínimo. `POST /api/reset` y el cambio de `VERSION_SESION` borran el estado clínico.
- **Transición:** `TRANSICION_TRATAMIENTO` («Gracias, ya tengo tus datos mínimos…») con `siguiente_fase="tratamiento"` y `historial=[]`. Antes de devolverla, guarda `completado=True`. `historial.intake_validado()` permite a `flujo.py` comprobar la validez de forma estructural. Cuando el intake es válido, `flujo.py` hace handoff a `tratamiento.responder` y el plan se muestra en el mismo turno; el mensaje de transición solo se usa si el handoff no está registrado (p. ej. en tests aislados).
- **Errores y degradación:** si Turso falla al reconocer síntomas, se registra un `WARNING` y se conserva el texto libre; el turno no se pierde. Si el estado de sesión no existe o es de otra versión, se crea uno nuevo. Un pedido de tratamiento con datos incompletos no cambia de fase: se sigue preguntando lo que falta.

### [Helper] `historial/sintomas.py` — Reconocimiento de síntomas

- **Propósito:** reconocer en el texto libre del cliente los síntomas registrados en las tablas existentes de Turso, sin LLM y sin escribir en la base de datos.
- **Fuente (solo `SELECT`):**
  ```sql
  SELECT s.id, s.nombre, s.peso, a.alias
  FROM enf_sintomas AS s
  LEFT JOIN enf_sintoma_alias AS a ON a.sintoma_id = s.id
  ORDER BY s.peso DESC, s.nombre ASC
  ```
  `enf_sintomas` tiene `(id, nombre, peso)` y `enf_sintoma_alias` tiene `(id, sintoma_id, alias)`. No se crean ni modifican tablas.
- **Función:** `reconocer_sintomas(texto) → [{id, nombre, peso, coincidencia}]`. Devuelve máximo 5 coincidencias. Ante un fallo de Turso devuelve `[]`.
- **Caché:** las filas se cachean en memoria `_TTL_CACHE = 3600` s por proceso; `limpiar_cache()` la vacía. Si Turso falla y hay caché previa, se usa la última copia buena.
- **Normalización:** minúsculas, sin tildes/ñ, sin puntuación y espacios simples. Se aplican expansiones coloquiales mínimas («me duele la cabeza» → «dolor de cabeza», «no puedo dormir» → «insomnio», «me duele el estómago» → «dolor abdominal») y luego se valida contra la tabla.
- **Estrategia:** (1) coincidencia de frase completa contra `nombre` y `alias`; (2) si un alias coincide con el nombre de otro síntoma, se descarta el alias ambiguo (la tabla tiene entradas cruzadas, p. ej. «dolor de cabeza» apunta a «náuseas»): manda el nombre exacto; (3) se conservan las frases más específicas y se descartan las contenidas en otra más larga («dolor» dentro de «dolor de cabeza»); (4) si no hay frase completa, se buscan palabras significativas dentro de los **nombres** (no de los alias, que son más ruidosos), excluyendo genéricos como «dolor» o «malestar».
- **Privacidad:** no registra el texto del cliente; solo loguea cuántos síntomas reconoció y por qué método (`frase`/`palabra`).
- **Modo de prueba:** este módulo **no** se filtra por `MODO_PRUEBA`; reconoce síntomas de todo el catálogo de `enf_sintomas`. El límite de enfermedades se aplica después, en `tratamiento/database.py`.

### [Herramienta] `enrich_products.py` — Limpieza y enriquecimiento del catálogo

- **Propósito:** script **independiente del chatbot** (no es una fase de `flujo.py`) que limpia y completa los campos de venta de la tabla `productos`: recorre las filas **pendientes** (`IFNULL(info_completada, 0) = 0`) en orden de `id`, busca cada producto en la web (Tavily) y pide a Groq una ficha estructurada. Es **reanudable**: cada fila escrita queda con `info_completada = 1`, así que se puede parar con Ctrl+C y continuar después (solo procesa los `0` que queden). Modos: `python enrich_products.py` (procesa pendientes y escribe en Turso), `python enrich_products.py --id N` (procesa solo ese producto, aunque ya tenga `info_completada = 1`; útil para reprocesar o diagnosticar una fila), `python enrich_products.py --test` (simulación con las 10 primeras pendientes: imprime el JSON que se escribiría, **no** toca Turso y resume OK/SKIPPED/ERROR) y `python enrich_products.py --reset` (marca **todas** las filas con `info_completada = 0` — pasada completa desde cero — y sale). Al terminar (o con Ctrl+C) muestra los contadores y cuántos pendientes quedan; las filas `SKIPPED` quedan en 0 y se reintentan en la siguiente ejecución.
- **Variables de entorno (`.env`):** acepta `TURSO_DATABASE_URL`/`TURSO_AUTH_TOKEN`, `TAVILY_API_KEY` y, para Groq, usa **todas las keys** disponibles (`GROQ_API_KEY` + todas las de `GROQ_API_KEYS`, sin duplicados). Si faltan las de Turso, cae a los nombres del proyecto (`TURSO_URL`/`TURSO_TOKEN`). Faltando credenciales termina con un error claro.
- **Acceso a Turso (HTTP v2 + comprobación de escritura):** consulta y escribe mediante la API HTTP v2 (pipeline) con `httpx`, no con `libsql-client`: el endpoint legacy `v1/execute` del SDK no propaga los errores de escritura y un token de solo lectura revienta como `KeyError: 'result'` sin contexto. Al arrancar hace un UPDATE no-op (`id = -1`, no toca filas) para comprobar el permiso: si el token no puede escribir, el run real **aborta antes de gastar cuota** de Tavily/Groq (y `--test` solo avisa). El `TURSO_TOKEN` del chatbot es de solo lectura: para enriquecer hay que agregar un token de escritura (`turso db tokens create <base-de-datos>`) como `TURSO_AUTH_TOKEN`, que el script prefiere.
- **Modelo Groq:** `llama-3.1-8b-instant` si la cuenta tiene acceso; si no (en las keys actuales devuelve 404 `model_not_found`), degrada a `qwen/qwen3.8-27b` — un modelo distinto de los del chatbot para no gastar su cuota diaria (TPD).
- **Flujo por producto:** (1) Tavily con `"{nombre_producto} {marca} Ecuador ficha técnica dosis contraindicaciones"` (la marca se omite si es null/vacía), `search_depth="advanced"` y `max_results=3`; (2) los resultados pasan a Groq con el system prompt de fichas (JSON estricto con `confianza`; el prompt prohíbe escribir frases sobre datos ausentes o sobre la búsqueda — "no se especifica", "no detallado en resultados"… — y exige que `dosis`/`como_tomar` sean del producto o `null`); (3) si Groq devuelve **todos** los campos `null` (resultados de otro producto o marca), se repite la llamada solo con nombre y marca; (4) decisión: `confianza` alta/media → se actualiza la fila con `info_completada = 1`; baja o todo `null` → la fila no se toca y se loguea `SKIPPED`. Cada fila OK imprime en consola el JSON completo de los campos escritos (en `--test` y en modo real). Tras cada UPDATE el script **verifica la escritura releyendo la fila** (y exige `affected_row_count > 0`): si la fila no quedó como se escribió (p. ej. un guardado del panel de administración la revirtió), lo loguea como `ERROR … la fila fue revertida/mismatch tras escribir`. La URL de la base usada se imprime al arrancar.
- **Campos que puede escribir (únicamente estos):** `descripcion`, `categoria`, `subcategoria`, `nombre_producto`, `marca`, `para_que_sirve`, `como_tomar`, `dosis`, `via_administracion`, `edad_recomendada`, `contraindicaciones`, `advertencias`, `recomendaciones`, `slug`, `info_completada`. Los campos que Groq devuelve en `null` **no se escriben** (no borra datos existentes; además `descripcion` es NOT NULL en Turso) y el `slug` lo calcula el script en código (`nombre-del-producto-marca`, minúsculas, sin tildes ni caracteres especiales).
- **Rate limiting y cuota Groq:** `sleep(2)` entre productos y `sleep(1)` entre Tavily y Groq del mismo producto. Ante un 429 se distingue el tipo: **TPD** (tokens/día agotados — el plan gratuito de `qwen/qwen3.8-27b` da ~200k/día por cuenta, unos 40-70 productos) → bloquea esa key hasta su `retry-after` y **rota a la siguiente** (las keys de `GROQ_API_KEYS` pueden ser de cuentas distintas, cada una con su propia cuota); **TPM** (por minuto) → `sleep(15)` hasta 3 intentos. Si **todas** las keys están bloqueadas por TPD, el run **se pausa solo** (espera al `retry-after` de Groq, informando hora de reanudación y avance cada 2 min) y **reanuda automáticamente** al liberarse cuota — no hay que relanzar el script; hay un tope de seguridad de 6 h de espera por producto (si se alcanza, el producto queda en 0 y se pasa al siguiente). El chequeo se hace antes de cada producto y también dentro de la llamada a Groq. Los fragmentos de Tavily se recortan a 1500 chars para alargar la cuota. Ante otros fallos de JSON hace un único reintento sin `response_format` (mismo patrón que el extractor).
- **Log:** una línea por producto en `enrich_log.txt` (raíz del proyecto; excluido en `.gitignore`, igual que `*.log`):
  `[OK]      id=15 | nombre | confianza=alta` · `[SKIPPED] id=23 | nombre | razón: confianza baja` · `[ERROR]   id=67 | nombre | razón: Groq 429 sin recuperación`.

### [Servidor] `app.py` — Aplicación Flask

- **Propósito:** Punto de entrada web: valida la petición, delega en `flujo.despachar` y serializa JSON. **No contiene lógica de fases.**
- **Arranque:** `validar_config()` se ejecuta al importar el módulo; si faltan credenciales, la app no arranca (error claro en logs, en lugar de fallar en la primera petición).
- **Rate limiting:** Flask-Limiter limita `/api/chat` a 30 req/minuto y 500/día por IP, y `/api/logs` a 60 req/minuto (almacenamiento en memoria; con 1 worker los contadores y el buffer de logs son coherentes). `/api/health` está exento para que los monitores puedan consultarlo sin restricciones.
- **Seguridad de sesión:** cookies `HttpOnly`, `SameSite=Lax` y `Secure` activado en Render (`RENDER` presente en el entorno).
- **Observabilidad:** registra el inicio y fin de cada petición (`fase`, mensaje recortado, latencia total, respuesta recortada), los rechazos 400 y las excepciones con traceback. **Excepción de privacidad:** cuando la fase de origen o destino es `historial`, `tratamiento` o `venta`, el mensaje y la respuesta se sustituyen por `<omitido por privacidad>` para no guardar datos de salud, nombres/teléfonos ni contenido del pedido en el buffer de logs.
- **Rutas:**

| Método y ruta | Descripción |
|---------------|-------------|
| `GET /` | Inicializa la sesión si está vacía y renderiza `templates/index.html`. |
| `GET /api/health` | Salud del servicio: `{"status":"ok"}` sin llamar a Groq. Con `?deep=1` ejecuta `SELECT 1` en Turso (200/503 JSON). Exento de rate limit. |
| `POST /api/chat` | Recibe `{"mensaje": "..."}`, despacha según `session['fase']`. Limitado a 30 req/min y 500/día por IP. |
| `GET /api/logs` | Devuelve las últimas entradas del buffer (`?limit=1..500`). Si `LOGS_TOKEN` está definido, exige `?token=` o la cabecera `X-Logs-Token`. |
| `POST /api/logs/clear` | Vacía el buffer de logs del servidor (botón Limpiar del panel). Mismo token que `/api/logs`. |
| `POST /api/reset` | `session.clear()`; devuelve `{"status": "ok"}`. |

- **Sesión:** `app.secret_key = core.config.SECRET_KEY` (única fuente). Al ser obligatoria, `validar_config()` garantiza que nunca se firme con un default público.
- **Versión de sesión (`VERSION_SESION = 4`):** si la cookie no trae la versión actual (`_v`), la sesión se reinicia a `saludo`. Evita que una fase, un estado de producto antiguo (Mucolipto) o un historial clínico de una versión anterior sigan activos tras un despliegue. Además, `app.py` compacta el historial con `core.sesion.compactar_historial` al leer y al escribir, y `session.clear()` (reset o versión vieja) borra también `historial_clinico`.
- **Handlers globales (`@app.errorhandler`):** `404`, `429`, `500` y `Exception` genérico devuelven siempre JSON con clave `respuesta`. Al usuario se le muestra un mensaje genérico; el traceback se imprime en logs con el prefijo `[EXCEPCIÓN NO MANEJADA]` o `[ERROR en /api/chat]`.
- **Delegación:** compacta el historial con `core.sesion.compactar_historial`, entrega `(fase, mensaje, historial)` a `flujo.despachar`, guarda la fase y vuelve a compactar el historial devuelto. Las reglas de transición viven en los componentes y en `flujo.py`, no aquí.

### [Frontend] `templates/index.html` + `static/`

- **`index.html`:** layout de chat (header con marca SALUS, botones de logs y reset, mensajes, formulario de entrada), panel lateral de logs y favicon inline (SVG ⚕️). Carga la fuente Outfit de Google Fonts.
- **`script.js`:**
  - Envía el mensaje con `fetch('/api/chat')` y renderiza la respuesta del bot.
  - Indicador de escritura animado (3 puntos) mientras espera.
  - Convierte cualquier URL de la respuesta en un enlace con texto `Ver Producto` (`target="_blank"`), limpiando la puntuación pegada (paréntesis, punto, coma) para que el enlace no salga roto.
  - Botón de reset con `confirm()` → `POST /api/reset` y limpia el DOM.
  - Bloquea input y botón de envío durante la petición (evita dobles envíos).
  - **Panel de logs:** el botón de terminal abre un panel lateral oscuro que consulta `/api/logs?limit=200` cada 3 s; colorea por nivel (`INFO`/`WARNING`/`ERROR`), muestra hora/módulo/mensaje, auto-scroll configurable y botones **Copiar** (portapapeles con formato `[hora] NIVEL módulo: mensaje`) y **Limpiar** (vacía el buffer del servidor vía `POST /api/logs/clear`). El texto se inserta con `textContent` (sin XSS).
- **`style.css`:** tema verde (`--primary: #10b981`), variables CSS en `:root`, glassmorphism suave (`rgba` + blur), animaciones `fadeIn` / `pulse` / `typing`, burbujas diferenciadas para usuario/bot/sistema, estilos del panel de logs (tema consola oscura, responsive) y scrollbar personalizada.

### ~~[Legacy] `*/FASE1.py`, `asesoria/groq_cliente.py`, `producto/groq_cliente.py`~~ (eliminados)

> [!NOTE]
> Los módulos monolíticos `FASE1.py` y los clientes Groq duplicados por paquete fueron **eliminados** del proyecto. La lógica vigente es la refactorizada (`asesoria/asesoria.py`, `producto/producto.py`, `core/groq_cliente.py`). Si se necesitan como referencia, siguen disponibles en el historial de Git.

---

## 5. Esquema de Datos

### A. Tablas Turso `enf_sintomas` y `enf_sintoma_alias`

Las usa `historial/sintomas.py` **solo con `SELECT`** para reconocer síntomas. No se crean ni modifican tablas.

| Tabla | Columnas | Uso en SALUS |
|-------|----------|--------------|
| `enf_sintomas` | `id` INTEGER PK, `nombre` TEXT NOT NULL, `peso` REAL DEFAULT 1 | Catálogo de 342 síntomas; `peso` ordena/prioriza. |
| `enf_sintoma_alias` | `id` INTEGER PK, `sintoma_id` INTEGER NOT NULL, `alias` TEXT NOT NULL | 1,147 alias para reconocer el lenguaje del cliente. |

```sql
SELECT s.id, s.nombre, s.peso, a.alias
FROM enf_sintomas AS s
LEFT JOIN enf_sintoma_alias AS a ON a.sintoma_id = s.id
ORDER BY s.peso DESC, s.nombre ASC
```

> [!NOTE]
> La tabla de alias tiene entradas cruzadas (p. ej. «dolor de cabeza» aparece asociada a «náuseas» o «fiebre»). El reconocedor prioriza el nombre exacto del síntoma y descarta el alias cuando coincide con el nombre de otro registro, para no generar falsos positivos. Los datos clínicos del cliente **no** se guardan en estas tablas ni en ninguna otra de Turso.

### B. Tablas Turso de enfermedades y tratamientos

Las usa `tratamiento/database.py` **solo con `SELECT`**:

| Tabla | Columnas relevantes | Uso en SALUS |
|-------|---------------------|--------------|
| `enf_enfermedades` | `id` INTEGER PK, `nombre` TEXT, `descripcion` TEXT, `categoria_id` INTEGER, `codigo_cie10` TEXT NULL | Catálogo de enfermedades; `codigo_cie10` se agregó con `migracion_cie10.py`. |
| `enf_enfermedad_sintoma` | `enfermedad_id` INTEGER, `sintoma_id` INTEGER (PK compuesta) | Relaciona enfermedades con síntomas para el ranking por peso. |
| `tratamientos` | `id` INTEGER PK, `nombre` TEXT, `descripcion` TEXT, `enfermedad_id` INTEGER, `tipo` TEXT, `duracion_dias` INTEGER | Protocolos por enfermedad. |
| `tratamiento_productos` | `id` INTEGER PK, `tratamiento_id` INTEGER, `producto_id` INTEGER, `dosis` TEXT, `frecuencia` TEXT, `duracion_dias` INTEGER, `orden` INTEGER | Productos y pauta de cada protocolo. |
| `enf_enfermedad_precaucion` | `id` INTEGER PK, `enfermedad_id` INTEGER, `precaucion` TEXT | Precauciones que se muestran siempre. |

```sql
SELECT e.id, e.nombre, e.descripcion, e.codigo_cie10,
       SUM(s.peso) AS puntuacion, COUNT(*) AS coincidencias
FROM enf_enfermedades e
JOIN enf_enfermedad_sintoma es ON es.enfermedad_id = e.id
JOIN enf_sintomas s ON s.id = es.sintoma_id
WHERE es.sintoma_id IN (?, ?, …)
GROUP BY e.id, e.nombre, e.descripcion, e.codigo_cie10
ORDER BY puntuacion DESC, coincidencias DESC, e.nombre ASC
LIMIT 3
```

> [!IMPORTANT]
> `codigo_cie10` es el **único cambio de esquema** del proyecto y es opcional (`NULL`). El script `migracion_cie10.py` es idempotente: comprueba `PRAGMA table_info(enf_enfermedades)` y solo ejecuta `ALTER TABLE ... ADD COLUMN codigo_cie10 TEXT` si falta. Requiere un token de escritura (`TURSO_AUTH_TOKEN`); el del chatbot es de solo lectura. Los datos de salud del cliente nunca se escriben en estas tablas.

### C. Tabla Turso `productos`

Columnas consultadas por `producto/database.py` (el esquema completo de la tabla puede tener más columnas):

| Columna | Tipo lógico | Uso en SALUS |
|---------|-------------|--------------|
| `nombre_producto` | TEXT | Nombre mostrado y campo de búsqueda `LIKE`. |
| `marca` | TEXT | Se pasa al prompt del vendedor. |
| `descripcion` | TEXT | Campo de búsqueda `LIKE` y contexto para la IA. |
| `precio1` | REAL/INTEGER | Precio que el vendedor comunica; se formatea como `$12.00` (clave `precio`). |
| `slug` | TEXT | Construye `https://www.naturesgreenec.com/producto/{slug}`. |
| `para_que_sirve` | TEXT | Contexto para el vendedor (1 frase en la respuesta). |
| `como_tomar` | TEXT | Solo se envía al vendedor si `requiere_web` (el cliente pide cómo se toma); se cita literal. |
| `dosis` | TEXT | Solo se envía al vendedor si `requiere_web`; se cita literal. |
| `via_administracion` | TEXT | Solo se envía al vendedor si `requiere_web`; se cita literal. |
| `edad_recomendada` | TEXT | Solo se envía al vendedor si `requiere_web`; se cita al explicar el modo de uso. |
| `contraindicaciones` | TEXT | Solo se envía al vendedor si `requiere_web`; se cita literal al explicar el modo de uso. |
| `advertencias` | TEXT | Solo se envía al vendedor si `requiere_web`; se cita literal al explicar el modo de uso. |
| `recomendaciones` | TEXT | **No se envía al vendedor** (estilo de vida). |
| `stock` | INTEGER | Se transforma en `disponible = (stock > 0)`; `stock > 0` se ordena antes que agotados en producto. En tratamiento no filtra por defecto; solo con `FILTRAR_DISPONIBILIDAD = True` se exige `stock > 0`. |
| `oculto` | INTEGER | **No se filtra por defecto** (ni en producto ni en tratamiento); la tienda lo usa para su propia visibilidad. `tratamiento` solo lo filtra si `FILTRAR_DISPONIBILIDAD = True`. |
| `foto_url` | TEXT | Ranking: +1 si tiene foto. |
| `video_url` | TEXT | Ranking: +1 si tiene video. |
| `info_completada` | INTEGER | Ranking: +1 si la información está completa. |
| `categoria_id` | INTEGER | Ranking: +1 si pertenece a una categoría. |
| `star` / `superstar` | INTEGER | Ranking: +1 si es destacado (`star` o `superstar` > 0). |

> [!NOTE]
> La consulta devuelve hasta `LIMITE_PRODUCTOS` coincidencias (default 6, configurable) **ordenadas por relevancia** (nombre > marca > descripción), **coincidencia de la necesidad** en `para_que_sirve`/`descripcion`, **stock > 0** y desempate por nombre. El vendedor las recibe todas (vista reducida) y compara/recomienda; con lista vacía responde que no lo encontró y pregunta qué busca.

### D. Tablas Turso del checkout (`producto_categoria`, `clientes`, `facturas`, `factura_items`)

Las usa `venta/` para precios/promos y para registrar el pedido:

| Tabla | Columnas usadas | Uso en SALUS |
|-------|-----------------|--------------|
| `producto_categoria` | `producto_id`, `categoria_id`, `tipo_promo`, `valor_promo`, `descripcion_promo` | Promo por producto: `MIN(tipo_promo)` y `MIN(valor_promo)` sobre todas sus filas, igual que la tienda. |
| `clientes` | `id`, `nombre`, `telefono` UNIQUE, `email`, `direccion` | Cliente anónimo web: `nombre='Cliente Web (Sin Registro)'`, `telefono='web_' || abs(random())`, email/dirección vacíos. |
| `facturas` | `id` TEXT PK, `cliente_id`, `usuario_id`, `afiliado_id`, `estado`, `subtotal`, `descuento`, `total`, `clave_pedido`, `notas` | Pedido web: `estado='solicitado'`, `usuario_id=NULL`, `clave_pedido=PIN`, `afiliado_id` de sesión o NULL. |
| `factura_items` | `id`, `factura_id`, `producto_id`, `cantidad`, `precio_unitario`, `subtotal` | Detalle con precio congelado y subtotal con promo. |

```sql
SELECT p.id, p.nombre_producto, p.precio1, p.slug, p.stock, p.oculto,
       (SELECT MIN(pc.tipo_promo) FROM producto_categoria pc
         WHERE pc.producto_id = p.id AND pc.tipo_promo IS NOT NULL
           AND pc.tipo_promo != '') AS tipo_promo,
       (SELECT MIN(pc.valor_promo) FROM producto_categoria pc
         WHERE pc.producto_id = p.id AND pc.tipo_promo IS NOT NULL
           AND pc.tipo_promo != '') AS valor_promo
FROM productos p
WHERE p.id IN (?, ?, …)
```

> [!IMPORTANT]
> `venta` solo ejecuta `INSERT` en `clientes`, `facturas` y `factura_items`, y `SELECT` para cargar productos/promos. **No** escribe datos de salud en la factura, los ítems ni `notas`. El `db.batch` de `libsql_client` envuelve las escrituras en `BEGIN` + `COMMIT` condicional + `ROLLBACK` automático si falla. La confirmación usa `TURSO_TOKEN_ESCRITURA` (token con permiso de escritura); con un token de solo lectura falla sin generar PIN.

### E. Contrato del dict `producto` (salida de `buscar_producto`)

```json
{
  "nombre": "…", "marca": "…", "descripcion": "…", "precio": "$12.00",
  "enlace": "https://www.naturesgreenec.com/producto/slug",
  "para_que_sirve": "…", "como_tomar": "…", "dosis": "…",
  "via_administracion": "…", "edad_recomendada": "…",
  "contraindicaciones": "…", "advertencias": "…", "recomendaciones": "…",
  "disponible": true
}
```

### F. Formato de respuesta HTTP de `/api/chat`

```json
{
  "respuesta": "Texto que se muestra al usuario",
  "fase": "saludo | atencion | asesoria | producto | tratamiento | venta | historial"
}
```

> [!NOTE]
> Todas las ramas de `app.py` devuelven exactamente el mismo formato (`respuesta` + `fase`). El banner de debug se eliminó en la sesión de endurecimiento.

### G. Estado de sesión (`session`)

| Clave | Tipo | Descripción |
|-------|------|-------------|
| `fase` | str | Fase activa: `saludo` (default), `atencion`, `asesoria`, `producto`, `tratamiento`, `venta` o `historial`. |
| `historial` | list[dict] | Solo texto: últimos `HISTORIAL_TURNOS*2` mensajes `user`/`assistant` (cada uno recortado a 300 caracteres), más **un** mensaje `system` con `__salus_estado__` cuando la fase es `producto`. No incluye prompts de fase ni JSON de clasificación. Se **vacía** al cambiar de fase. `historial` nunca contiene datos clínicos. |
| `historial_clinico` | dict | Estado exclusivo de la fase `historial`: `{v, modo, datos{sintomas, sintomas_texto, desde_cuando, edad, embarazo_lactancia, enfermedades, medicamentos, alergias}, preguntado, completado}`. Solo existe en la sesión; nunca se escribe en Turso. Se borra con `session.clear()` (reset o cambio de versión). |
| `tratamiento_actual` | dict | Estado compacto de la fase `tratamiento`: `{v, firma, presentado}`. `firma` es un hash SHA-256 corto de los datos clínicos relevantes (no guarda valores) y `presentado` evita vender antes de mostrar el plan. No se escribe en Turso. |
| `venta_seed` | dict | Semilla de entrada a `venta`: `{v, modo: "nuevo|agregar", items: [{producto_id|slug|nombre, cantidad}]}`. Solo referencias de producto, sin datos de salud. La consumen `tratamiento`/`producto`. |
| `venta_actual` | dict | Carrito y checkout en curso: `{v, items[{producto_id, nombre, cantidad, precio_original, precio_unitario, subtotal, tipo_promo, valor_promo, promo, stock, oculto, disponible}], nombre, telefono, etapa}`. Vive solo en la sesión; no se escribe en Turso salvo la factura final. |
| `venta_agregando` | bool | Marca que el siguiente producto elegido en `producto` debe sumarse al carrito existente en lugar de iniciar uno nuevo. |
| `_v` | int | Versión del esquema de sesión (`VERSION_SESION = 4`). Si no coincide, la sesión se reinicia a `saludo` y se descarta el historial clínico anterior. |

> [!NOTE]
> El estado de producto dentro de `__salus_estado__` es `{producto_actual: {nombre, slug} | null, necesidad, presentacion, ofrecidos[6], ofrecidos_recientes[2]}`; cada reciente es `{nombre, slug, presentacion}`. Se guarda en **todos** los turnos de producto; si no hay producto, `producto_actual` queda `null`. `core.sesion.compactar_historial` se ejecuta al leer y escribir la sesión; el test de 10 turnos mantiene la cookie por debajo de 3 KB. Los prompts de fase se reinyectan en cada llamada y nunca se persisten.
>
> `historial_clinico` es independiente de `historial`: la fase clínica devuelve `historial=[]` y guarda los datos en su propia clave. Cada campo se recorta a 240 caracteres y se conservan hasta 8 síntomas; el test `test_cookie_con_historial_clinico_menor_4kb` verifica el peor caso práctico por debajo de 4 KB. La cookie de Flask está firmada, no cifrada: el contenido es legible por el cliente, por eso no se guarda información clínica innecesaria.
>
> `tratamiento_actual` guarda solo un hash de la firma clínica y el booleano `presentado`; no contiene nombres de enfermedades, productos ni valores del historial. La respuesta del plan también se devuelve con `historial=[]`.
>
> `venta_seed`/`venta_actual` contienen solo productos, cantidades, precios, nombre y teléfono del comprador; no incluyen datos clínicos. La factura, `factura_items` y `notas` tampoco los reciben. `app.py` omite los logs de la fase `venta` y de los handoffs desde ella.

---

## 6. Particularidades y Reglas de Negocio

1. **Clasificación de intenciones conservadora (Fase Atención):** el bot nunca asume que el cliente quiere comprar algo solo por mencionar un síntoma. Mientras la petición no sea explícita, la intención es `pendiente`. Si el bot hace una pregunta, la intención también debe ser `pendiente` (regla del prompt; el código no la valida). Esto evita transiciones de fase prematuras.
2. **Aislamiento por fase:** al cambiar de fase se descarta el historial anterior. Recepción, Asesoría y Producto usan prompts de sistema distintos; mezclarlos degradaría la calidad de la conversación. El prompt se reinyecta en cada llamada y `core.sesion.compactar_historial` evita persistirlo en la cookie.
3. **Asesoría con búsqueda inmediata:** cuando el asesor confirma `producto_encontrado`, el componente llama a `producto.responder(producto_sugerido, historial_limpio)`, donde `historial_limpio` son solo los últimos mensajes de texto, y devuelve **solo la respuesta de producto**. No concatena la recomendación del asesor. Si ya hay una necesidad concreta en el mensaje o el historial, el handoff es directo sin llamar al LLM. Si la búsqueda falla, se devuelve un mensaje genérico de catálogo no disponible (el error no se filtra al cliente).
4. **Venta conversacional y minimalista:** el vendedor conversa en 2 oraciones cortas (instrucción del prompt, sin validador que reemplace la respuesta); cuando el cliente solo nombra el producto, pregunta el tipo, presentación o marca agrupando las variantes que muestran los datos (p. ej. citrato/cloruro/glicinato) y no lidera con productos que solo mencionan el término; respeta la preferencia, compara opciones y recomienda una; menciona el precio (ya formateado con `$`) y el enlace de cada producto que nombre al presentarlo/compararlo/recomendarlo (en respuestas de un dato puntual no repite precio ni enlace si ya se dieron). Dosis, cantidades, contraindicaciones y advertencias **no** se muestran por iniciativa propia; solo si el cliente lo pide expresamente (`requiere_web`, p. ej. "¿cómo se toma?") el vendedor recibe `como_tomar`/`dosis`/`via_administracion`/`edad_recomendada`/`contraindicaciones`/`advertencias` de la ficha y cita el modo de uso **literalmente** para el producto exacto, mencionando también de forma breve las contraindicaciones, advertencias y edad. En repreguntas sobre lo mismo ("¿a qué hora?", "¿cada cuánto?") retoma lo ya dicho y lo complementa: la ficha es la fuente principal y la web solo añade lo que la ficha no dice, sin contradecirla ni sustituirla. No confirma con un simple "sí/no" un uso que la ficha no respalde ni agrega horarios, comidas concretas o repartos inventados ("con una comida" no autoriza "mañana o tarde", "con la cena" ni "como te resulte más cómodo"). Solo `recomendaciones` (estilo de vida) no se le envía nunca. Tampoco promete acciones que no existen (carrito, reservas). La verificación de stock está **activa**: `disponible` viaja al LLM y, si es `false`, debe avisar y ofrecer una alternativa con stock. Si la ficha es genérica ("calma y equilibrio", "bienestar general"), el vendedor se limita a nombre, precio y enlace; no reformula ni atribuye beneficios que no estén literalmente en `descripcion`/`para_que_sirve`. Si el cliente pidió una presentación, el vendedor la recibe y no puede ofrecer otra sin avisar; si no hay stock en la pedida, lo dice y ofrece una alternativa indicando su presentación.
5. **Rotación de API Keys ante 401/429:** el cliente único `core/groq_cliente.py` recorre `API_KEYS` en orden y espera 2 s entre intentos. El 401 (key inválida o revocada) también dispara el salto a la siguiente key, no solo el 429 (rate limit). Garantiza estabilidad en la capa gratuita de Groq.
6. **Salida JSON estricta:** recepción, asesoría y extracción usan `response_format={"type": "json_object"}` y parsean con `json.loads`. El contrato de cada prompt es parte del código: cambiarlo exige actualizar el parseo en el mismo commit.
7. **Errores siempre en JSON:** los handlers globales de `app.py` impiden que Flask devuelva HTML de error, lo que rompería el `response.json()` del frontend.
8. **Protección de cuota:** el endpoint público `/api/chat` está limitado por IP (30 req/min, 500/día) y los errores internos nunca se muestran al usuario; ambos cambios protegen la cuota gratuita de Groq y evitan filtrar detalles internos.
9. **Logs efímeros y con datos recortados:** el buffer vive en memoria (no se escribe a disco), guarda las últimas `LOGS_BUFFER` entradas y recorta los textos. Las API keys siempre van enmascaradas. En las fases `historial` y `tratamiento` se omite el contenido del mensaje y de la respuesta (`<omitido por privacidad>`) para no registrar datos de salud. `/api/logs` usa `LOGS_TOKEN` si está definido; sin la variable queda abierto para desarrollo (ver §8).
10. **Producto ya no es terminal:** mantiene contexto entre turnos y puede derivar a `tratamiento` o `venta` cuando el cliente muestra esas intenciones; `POST /api/reset` (botón ↺) sigue volviendo al saludo.
11. **Historial, tratamiento y venta implementados:** `historial/` tiene dos modos, intake, reconocimiento de síntomas y validación. `tratamiento/` busca enfermedades por peso de síntomas, trae protocolos/productos/precauciones, aplica seguridad y disponibilidad, y presenta el plan. `venta/` arma el carrito con la semilla de tratamiento/producto, calcula promos de `producto_categoria`, pide nombre/teléfono, registra cliente anónimo + factura + ítems en una transacción y devuelve ID/PIN/WhatsApp. Se entra a `venta` desde `tratamiento` (plan aceptado) o desde `producto` (producto elegido).
12. **Saludo inicial:** la conversación arranca en `saludo`; el LLM genera una bienvenida variada (enfoques aleatorios) sin asumir productos, y el primer mensaje del cliente solo se usa como contexto (no se clasifica). A partir del siguiente turno, todo pasa por `atencion`.
13. **Contexto en producto:** extractor y vendedor reciben los últimos `HISTORIAL_TURNOS` turnos (default 4) mediante `producto/contexto.py`; por eso las referencias ("y bueno?", "y solo tienen ese?", "ese") se resuelven sin repetir el producto. Si el extractor no logra un término, la repregunta también la genera el LLM con ese contexto (nada de texto fijo) y con reglas anti-alucinación: no nombra ni recomienda productos ni opciones, no añade variantes/atributos que no estén literalmente en el contexto, ante saludos solo devuelve la cortesía sin ofrecer productos y no repregunta lo que el cliente ya explicó. El vendedor, por su parte, no repite "¿para qué lo necesitas?" si el motivo ya viene en los datos y no contradice datos ya dados en la conversación. El extractor solo llega a ese fallback si fallaron sus dos llamadas a Groq (la segunda sin modo JSON).
14. **Ranking de productos:** la búsqueda cubre nombre, descripción y marca; ordena por relevancia (nombre > marca > descripción), coincidencia de la necesidad en `para_que_sirve`/`descripcion`, stock > 0 y nombre. Los campos de la tienda (`foto_url`, `video_url`, `info_completada`, `categoria_id`, `star`/`superstar`) no participan en el chat. El chat consulta también los productos ocultos (`oculto = 1`) para poder recomendarlos. Los enlaces de producto se construyen siempre con `www`: `https://www.naturesgreenec.com/producto/{slug}`.
15. **Respaldo web con verificación (Tavily):** la web solo se consulta cuando la DB no alcanza (el extractor marcó `requiere_web` o Turso devolvió 0 filas); la consulta incluye la pregunta del cliente como contexto (p. ej. "efervescente"), se piden 2 resultados extra y el filtro de producto exacto acepta todas las palabras del término **o** las primeras palabras del nombre del catálogo (cubre fichas oficiales devueltas en otro idioma). El vendedor los usa solo si confirman el dato puntual pedido — incluido el **modo de uso** ("cómo se toma"), que la web puede confirmar cuando Turso no trae el campo —, usándolos **solo como verificación interna** (jamás se citan, mencionan ni enlazan: ver regla 19); si no, responde que no tiene el detalle confirmado. Está **prohibido afirmar o negar la presentación/formato** (efervescente, tableta, cápsula, sobre, líquido) cuando no aparece textualmente en datos o web, y reforzar suposiciones previas de la conversación. Las consultas se cachean en memoria (`WEB_CACHE_TTL`, `WEB_CACHE_MAX`), la web nunca habilita recomendar productos fuera del catálogo ni dar indicaciones médicas, contraindicaciones o advertencias, y la respuesta pasa por `_filtrar_enlaces` para eliminar cualquier URL externa.
16. **Tratamiento solo bajo pedido explícito:** comparar productos ya mostrados, preguntar por precios/cantidades o narrar un síntoma **no** cambia la intención a `tratamiento`; el extractor solo la marca cuando el cliente pide un tratamiento/plan como tal y, ante duda, elige `producto`. Así "¿cuál de los dos es mejor para dormir?" se responde dentro de `producto` y no deriva a `tratamiento`.
17. **Todo tratamiento pasa primero por el historial clínico:** una petición explícita de tratamiento se detecta en atención (ruta propia) o en producto (extractor) y se deriva a `historial`, nunca directo a `tratamiento`. La guarda central de `flujo.py` bloquea a nivel estructural cualquier transición a `tratamiento` cuya fase de origen no sea `historial` (defensa que no depende del LLM) y, además, exige `historial.intake_validado()` (síntomas, edad y medicamentos). Si el intake está incompleto, responde `TRANSICION_INTAKE_INCOMPLETO` y permanece en `historial`. Si el bot hace una pregunta, no cambia de fase.
18. **Ahorro de cuota Groq (TPD):** medido con datos reales, un mensaje de producto costaba ~5,600 tokens (69% reglas de prompts, 26% datos de la DB, 4% contexto; la web añade ~400). Dieta aplicada: extractor en modelo propio (`openai/gpt-oss-120b`, otro TPD), extractor **omitido** en seguimientos claros (~-1,800 tok; un "¿a qué hora?" pasa de ~5,600 a ~3,200), `LIMITE_PRODUCTOS` 8→6 y `descripcion`/`para_que_sirve` recortadas a 200 chars (~-560 tok), 429 por TPD sin reintento (`es_limite_diario`) y `max_retries=0`; si el extractor falla se reutiliza el estado `__salus_estado__`, si el vendedor falla se responde un texto determinista (`_respuesta_sin_llm`) y sin estado ni cuota se responde `MENSAJE_SIN_CUOTA`. El TPD es por **organización**, no por key: varias keys de la misma cuenta no suman cuota.
19. **Enlaces únicamente de naturesgreenec.com (regla dura):** el chat nunca comparte ni menciona enlaces, precios, disponibilidad ni contenido de otras webs (la marca, la competencia u otras tiendas). Los fragmentos de Tavily son **solo verificación interna** y jamás se citan. Toda respuesta del vendedor pasa por `_filtrar_enlaces` (`producto/vendedor.py`): las URLs externas se eliminan (la oración completa si solo contiene URLs externas) antes de mostrarse, con `WARNING` en logs; si el filtrado deja la respuesta vacía, se responde con datos del catálogo. Si el cliente pide una variante que no está en el catálogo, se dice con claridad y se ofrece la más parecida, sin señalar que otra tienda o la marca sí la tiene. Caso real que originó la regla: "¿no tiene en polvo?" respondió citando la página oficial de Only Natural y su precio.
20. **Consulta por síntoma sin producto:** si el cliente pide "algo para el estrés" dentro de la fase producto, el extractor no fuerza un término: devuelve `necesidad="estrés"` y `busqueda=["valeriana", "pasiflora", ...]`. `producto.py` prueba **todos** los términos **en paralelo**, consolida y ordena por relevancia/necesidad/stock/nombre; si ninguno existe, repregunta. Si pide una presentación ("cápsulas", "gotas"…), se filtra por nombre (y por `como_tomar` para gotas) y se busca por necesidad + presentación; si no hay stock en esa presentación, se avisa y se ofrece una alternativa indicando su presentación. En un seguimiento que pide "otro producto" o "más barato", `buscar_por_necesidad` busca por la necesidad y excluye `ofrecidos`. Un saludo o "¿cómo estás?" con la conversación en curso responde breve sin volver a saludar y retoma la necesidad vigente. No se busca el síntoma literal en `descripcion` porque el texto genérico de las fichas ("estrés oxidativo") devolvería productos irrelevantes.
21. **Estado compacto y cookie:** `core.sesion.compactar_historial` elimina prompts de fase y JSON de clasificación, recorta cada mensaje a 300 caracteres, conserva los últimos 4 turnos y un único `__salus_estado__`. El estado de producto es `{producto_actual: {nombre, slug} | null, necesidad, presentacion, ofrecidos[6], ofrecidos_recientes[2]}` y se guarda en **todos** los turnos; si no hay producto, queda `null`. `ofrecidos_recientes` resuelve “el gotero”, “el de cápsulas”, “el primero” y “el segundo”. `app.py` compacta al leer y escribir y `VERSION_SESION = 4`. Tests: cookie < 3 KB tras 10 turnos de producto (medida ~1,65 KB) y cookie con historial clínico completo < 4 KB (medida ~2,4 KB en el peor caso práctico).
22. **Contradicciones retiradas:** ya no se descarta un término porque la ficha no contenga la necesidad (se eliminó la guardia R28 y la línea 54 del prompt del extractor). Si el extractor devuelve un término explícito, ese término manda; R25 solo aplica cuando no hay término. Las referencias “el gotero”, “el de cápsulas”, “el primero” y “el segundo” se resuelven contra `ofrecidos_recientes` antes de buscar por necesidad, y la respuesta se acota a ese producto. Ya no hay validador de número de oraciones/caracteres, regeneración ni plantilla de recorte: la respuesta del vendedor se conserva y la brevedad es solo una instrucción del prompt. El producto vigente se fija al producto sobre el que se respondió, no al anterior; en recomendaciones/comparaciones se permite cambiar. “Cada cuánto”, “cada cuántas horas” y “cuántas veces al día” cuentan como dato puntual y activan `requiere_web`. Los topes duros que quedan son enlaces solo de la tienda, stock, datos médicos literales y no inventar producto/precio/disponibilidad.
23. **Historial clínico en sesión (LOPDP), no en Turso:** el intake de `historial` guarda los siete campos en `session['historial_clinico']`, con su propia clave, y devuelve `historial=[]`. No se crean tablas ni se escribe en la base de datos: `enf_sintomas`/`enf_sintoma_alias` solo se consultan con `SELECT` para reconocer síntomas. Los logs nunca incluyen los valores clínicos. La validación mínima es síntomas + edad (1-120) + medicamentos; si falta alguno, se repite la pregunta. La transición a `tratamiento` solo ocurre con el intake validado (guarda central en `flujo.py`). `VERSION_SESION = 4` invalida cookies anteriores y `POST /api/reset` borra el estado clínico.
24. **Tratamiento orientativo, nunca diagnóstico:** `tratamiento` es determinista y sin LLM. Busca como máximo 3 enfermedades por la suma de `enf_sintomas.peso`, trae todos sus protocolos/productos y precauciones, y muestra siempre el `codigo_cie10` si existe y el aviso `⚠️ SALUS orienta y no reemplaza la valoración de un profesional de salud.` Ante señales de gravedad (dolor en el pecho, dificultad para respirar, sangrado, pérdida de conciencia, convulsiones, fiebre alta, etc.) o si no hay coincidencias/productos seguros, recomienda acudir a un profesional y **no propone productos**.
25. **Disponibilidad y seguridad en tratamiento:** `FILTRAR_DISPONIBILIDAD = False` por defecto; al activarlo solo muestra productos con `oculto = 0` y `stock > 0`. El filtro de seguridad está **siempre activo** (`tratamiento/seguridad.py`) y descarta o advierte según edad, embarazo/lactancia, enfermedades, medicamentos y alergias del historial. Los productos descartados no se muestran; los que quedan con advertencia se marcan con `⚠️` y se indica cuántos se omitieron por seguridad.
26. **Migración CIE-10 idempotente:** `migracion_cie10.py` agrega `codigo_cie10 TEXT NULL` a `enf_enfermedades` solo si falta (`PRAGMA table_info` + `ALTER TABLE`). Es el único cambio de esquema permitido; el resto de la fase usa solo `SELECT`. Requiere token de escritura (`TURSO_AUTH_TOKEN`); el token del chatbot es de solo lectura. La columna puede quedar `NULL` y el plan simplemente omite el CIE-10.
27. **Venta replica el checkout web de la tienda:** la promo se resuelve por producto con `MIN(tipo_promo)`/`MIN(valor_promo)` sobre `producto_categoria`, con las reglas `2x1` (con y sin valor de par), `descuento_pct`, `descuento_fijo` y `precio_especial`; si la promo es inválida se usa `precio1`. El resumen permite cambiar cantidades o quitar ítems antes de pedir nombre y teléfono.
28. **Factura y PIN:** al confirmar se crea un cliente anónimo (`telefono='web_' || random()`), una factura `NG + AAAAMMDD + NNNNN` con `estado='solicitado'`, `usuario_id=NULL`, subtotal original, descuento y total, y el PIN de 4 dígitos en `clave_pedido`; se insertan los ítems con precio congelado y subtotal. Todo va en un único `db.batch` transaccional (BEGIN/COMMIT condicional/ROLLBACK) y se respeta `afiliado_id` de la sesión. Si falla, no se muestra PIN y se pide reintentar.
29. **WhatsApp y privacidad de la venta:** el mensaje usa el mismo número y base que la tienda (`593963379526`, `https://api.whatsapp.com/send/`) con N° de pedido y PIN; agrega nombre/teléfono del cliente. La factura, los ítems y `notas` no contienen datos de salud; `app.py` omite los logs de `venta` y de los handoffs desde ella. `FILTRAR_DISPONIBILIDAD=False` permite vender productos ocultos/agotados (marcados «sin stock»); al activarlo se omiten y se informa.

---

## 7. Instalación y Guía de Uso

### A. Preparación del entorno

```bash
# 1. Clonar el repositorio
git clone https://github.com/Leecsito/Salus.git
cd Salus

# 2. Crear y activar entorno virtual (Windows)
python -m venv venv
.\venv\Scripts\activate

# 3. Instalar dependencias
pip install -r requirements.txt

# 4. Migración de esquema (una vez; idempotente)
python migracion_cie10.py
```

### B. Variables de entorno

1. Copiar `.env.example` a `.env`.
2. Completar: `GROQ_API_KEYS` (una o más keys separadas por coma), `TURSO_URL`, `TURSO_TOKEN` y `SECRET_KEY` (obligatoria; genera una con `python -c "import secrets; print(secrets.token_hex(32))"`). Para la fase `venta` y `migracion_cie10.py` define `TURSO_AUTH_TOKEN` con **permiso de escritura**. Opcionales: `GROQ_MODEL`, `HISTORIAL_TURNOS`, `LIMITE_PRODUCTOS`, `MODO_PRUEBA`, `PRUEBA_PRODUCTOS_IDS`, `PRUEBA_ENFERMEDADES_IDS`, `TAVILY_API_KEY` (habilita el respaldo web), `WEB_MAX_RESULTADOS`, `WEB_CACHE_TTL`, `WEB_CACHE_MAX`, `LOG_LEVEL` y `LOGS_BUFFER`.

> [!TIP]
> **Cómo ver los logs:** abre el botón de terminal (⎡>_⎦) del header → panel en vivo (con botones Copiar y Limpiar). No requiere token ni URL especial.

> [!IMPORTANT]
> `.env` está en `.gitignore`: nunca se sube al repositorio. En **Render**, definir las mismas variables en *Dashboard → Environment*.

| Variable | Requerida | Ejemplo | Descripción |
|----------|-----------|---------|-------------|
| `GROQ_API_KEYS` | Sí | `gsk_abc,gsk_def` | Keys separadas por coma; se rotan ante 401/429. |
| `GROQ_MODEL` | No | `openai/gpt-oss-20b` | Modelo Groq del diálogo. Si se omite, usa el default. |
| `GROQ_MODEL_EXTRACCION` | No | `openai/gpt-oss-120b` | Modelo del extractor (reparte la cuota diaria de tokens con el diálogo). Si se omite, usa el default. |
| `HISTORIAL_TURNOS` | No | `4` | Turnos recientes que extractor y vendedor usan como contexto y máximo de turnos de texto en la cookie. |
| `LIMITE_PRODUCTOS` | No | `6` | Máximo de productos que devuelve Turso y recibe el vendedor. |
| `MODO_PRUEBA` | No | `0` | Activa el modo de prueba (`1`, `true` o `sí`). Limita catálogo y enfermedades a las listas de IDs. Default: desactivado. |
| `PRUEBA_PRODUCTOS_IDS` | No* | `213,229,232` | IDs de productos permitidos en modo de prueba, separados por coma. *Obligatoria (no vacía) si `MODO_PRUEBA` está activo. |
| `PRUEBA_ENFERMEDADES_IDS` | No* | `8,77` | IDs de enfermedades permitidas en modo de prueba, separados por coma. *Obligatoria (no vacía) si `MODO_PRUEBA` está activo. |
| `TAVILY_API_KEY` | No | `tvly-…` | Key de Tavily para el respaldo web. Sin ella, la búsqueda web se omite. |
| `WEB_MAX_RESULTADOS` | No | `4` | Fragmentos web pedidos a Tavily por consulta. |
| `WEB_CACHE_TTL` | No | `21600` | TTL del caché de búsquedas web, en segundos (6 h). |
| `WEB_CACHE_MAX` | No | `200` | Entradas máximas del caché de búsquedas web. |
| `TURSO_URL` | Sí | `https://tu-db.turso.io` | URL de la base Turso (HTTPS). |
| `TURSO_TOKEN` | Sí | `eyJhbGci…` | Token de solo lectura del chatbot. |
| `TURSO_AUTH_TOKEN` | No | `eyJhbGci…` | Token con permiso de escritura para `venta` y `migracion_cie10.py`. Sin él, ambas operaciones caen a `TURSO_TOKEN` y pueden fallar por permisos. |
| `TURSO_DATABASE_URL` | No | `libsql://…` | URL alternativa para la migración; el script la traduce a HTTPS si hace falta. |
| `SECRET_KEY` | Sí | `token_hex(32)` | Firma de la cookie de sesión. Sin ella la app no arranca. |
| `LOG_LEVEL` | No | `INFO` | Nivel mínimo de logging (`DEBUG`, `INFO`, `WARNING`, `ERROR`). |
| `LOGS_BUFFER` | No | `500` | Entradas conservadas en memoria para el panel de logs. |
| `LOGS_TOKEN` | No | `token_largo` | Si se define, `/api/logs` y `/api/logs/clear` exigen `?token=` o `X-Logs-Token`. Sin él, el panel queda abierto (desarrollo). |
| `EVAL_SIMULAR_PEDIDO` | No | `1` | Solo evaluación: `confirmar_pedido` no escribe en Turso y devuelve `NGSIM` + fecha + secuencia. Default: desactivado. |
| `EVAL_LIMITE_CHAT` | No | `1000 per minute;10000 per day` | Solo evaluación: sube el límite de `/api/chat` en la instancia local para que el 429 del limitador no se confunda con el 429 de Groq. En producción se omite (30/min; 500/día). |
| `GROQ_BASE_URL` | No | `http://127.0.0.1:9000/v1` | Solo evaluación: apunta el SDK de Groq a un mock local para las pruebas de tolerancia. Vacío = API oficial. |

Ejemplo de configuración del modo de prueba para **Render** (las listas son obligatorias y no pueden quedar vacías mientras `MODO_PRUEBA=1`):

```env
MODO_PRUEBA=1
PRUEBA_PRODUCTOS_IDS=213,229,232,238,277,311,317,475,581,596,601,602,603,627,639,651,652,654,673,697,700,721,723,748,755,762,766,767,775,796,806,807,808,809,810,811,812,813,815,819,828,829,832,852,859,865,887,889,910,911,915,969,975,983,984,1285,1306,1345,1387,1402
PRUEBA_ENFERMEDADES_IDS=8,77
```

Al arrancar con el modo activo se registra `MODO_PRUEBA activo: N productos, M enfermedades`. Para volver al comportamiento normal, quitar `MODO_PRUEBA` o ponerlo en `0`.

### C. Ejecución local

```bash
python app.py
# → http://127.0.0.1:5000  (debug=True)
```

### D. Ejecución en producción (Render)

- El `Procfile` ya define el comando: `web: gunicorn app:app --workers 1 --threads 8 --timeout 120` (el timeout amplio evita cortes cuando el LLM tarda o la instancia despierta; 1 worker mantiene coherentes el buffer de logs y los límites por IP).
- Render inyecta las variables de entorno; `load_dotenv()` no encuentra `.env` y no hace nada. Para el respaldo web, definir también `TAVILY_API_KEY` (y opcionalmente `WEB_*`) en *Dashboard → Environment*.
- El plan gratuito puede **dormir** la instancia: la primera petición tras inactividad tarda unos segundos.
- **Despliegue automático:** el servicio de Render está conectado al repositorio GitHub (`Leecsito/Salus`). Con *Auto-Deploy* en **On Commit** (Dashboard → servicio → Settings → Build & Deploy), cada `git push` a la rama `main` dispara un redespliegue: **no hace falta ningún archivo adicional ni desplegar a mano**.

### E. Prueba de la API con `curl`

La conversación depende de la cookie de sesión; usar un cookie jar:

```bash
# Turno 1 — saludo
curl -c cookies.txt -X POST http://127.0.0.1:5000/api/chat \
  -H "Content-Type: application/json" \
  -d "{\"mensaje\": \"Hola, me duele la cabeza\"}"

# Turno 2 — misma sesión
curl -b cookies.txt -c cookies.txt -X POST http://127.0.0.1:5000/api/chat \
  -H "Content-Type: application/json" \
  -d "{\"mensaje\": \"¿Qué me recomiendas?\"}"

# Reset
curl -b cookies.txt -X POST http://127.0.0.1:5000/api/reset
```

### F. Evaluación de tesis (ISO/IEC 25010)

La carpeta `eval/` contiene el arnés de la Fase 6 del perfil de tesis:
100 consultas simuladas (35 bajo, 35 medio, 30 alto), disponibilidad,
tolerancia a fallos, recuperación y el análisis que genera tablas, gráficos e
informe. La validación funcional se guarda en `consultas.csv` con una columna
`revision_manual` (veredicto y justificación de los falsos negativos); el
informe reporta la tasa automática y la tasa con revisión manual. La comparación
antes/después del ranking por necesidad está en `eval/COMPARACION_BUSQUEDA.md`. Requiere las dependencias adicionales de `eval/requirements-eval.txt`
(`psutil`, `matplotlib`, `openpyxl` y `waitress`).

```bash
python eval/simulador.py              # 100 consultas (reanudable)
python eval/monitor_disponibilidad.py # Render cada 60 s, máx. 8 h
python eval/tolerancia.py             # 20 solicitudes por escenario de fallo
python eval/recuperacion.py           # 10 repeticiones por caso
python eval/analisis.py               # resumen.json, tablas.xlsx, PNG e informe
```

El simulador inyecta `MODO_PRUEBA=1` (60 productos; enfermedades 8 y 77) y
`EVAL_SIMULAR_PEDIDO=1` en el proceso hijo, de modo que la confirmación de
pedidos devuelve IDs `NGSIM...` sin escribir en Turso. La latencia se mide con
`time.perf_counter`, los recursos con `psutil` cada 1 s y la validación funcional
se guarda en `eval/resultados/consultas.csv`. `gunicorn` no arranca en Windows;
la instancia local usa `waitress` con 1 proceso y 8 hilos (en Render se mantiene
gunicorn). Los detalles y las salidas están en `eval/README.md`.

> [!NOTE]
> `/api/health` responde `{"status":"ok"}` sin llamar a Groq; con `?deep=1` hace
> un `SELECT 1` a Turso. Es el endpoint que usa el monitor de disponibilidad y
> está exento de rate limit.

---

## 8. Deuda Técnica y Buenas Prácticas

**Resueltas en la sesión de endurecimiento (2026-10):**

- Módulos legacy `*/FASE1.py` y clientes `groq_cliente.py` duplicados: **eliminados**; el cliente es único en `core/`.
- Reestructuración por componentes: `core/` (config, Groq, logs), una carpeta por fase y `flujo.py` como orquestador; `app.py` quedó sin lógica de fases.
- `.pyc` con credenciales eliminados del árbol y de Git; `__pycache__/` y `*.pyc` en `.gitignore`.
- `validar_config()`: ahora se invoca al arrancar `app.py`.
- `SECRET_KEY`: única fuente en `core/config.py`, obligatoria y sin default inseguro.
- Banner de debug: eliminado del frontend y de las respuestas JSON.
- Errores internos: ya no se exponen al usuario (solo mensajes genéricos; detalle en logs).
- Rate limiting por IP en `/api/chat` y timeout/workers de Gunicorn configurados.
- `requirements.txt` con versiones fijadas.
- Producto conversacional con contexto (sesión actual): historial reciente en extractor y vendedor, repregunta natural por LLM, handoff atención→producto en el mismo turno, `LIMITE_PRODUCTOS` configurable (hoy default 6), ranking por relevancia+necesidad+stock+nombre, búsqueda por nombre/descripción/marca, enlaces con `www` y limpieza de puntuación, precio formateado con `$`, vista reducida sin campos médicos, vendedor que pregunta presentación/marca antes de volcar opciones, respeta preferencias, compara/recomienda sin ficha y deriva a `tratamiento`/`venta`.
- Relevancia de búsqueda y agrupación por tipo: el ranking ahora prioriza coincidencias en nombre > marca > descripción (un producto que solo menciona "magnesio" en su descripción ya no desplaza a los que son de magnesio), el vendedor agrupa las variantes (citrato/cloruro/glicinato…) y pregunta cuál prefiere antes de listar, y la frase de transición de atención ya no adelanta información del producto.
- Búsqueda tolerante y respaldo web: la consulta a Turso ignora acentos y reintenta ante erratas (`vitamagnésio`/`vitamagensio` → `VITAMAGNESIO PLUS`); cuando el cliente pide un dato puntual del producto (`requiere_web` del extractor) o Turso no devuelve nada, `producto/buscador.py` consulta Tavily con filtro de producto exacto y caché en memoria, y el vendedor solo responde si los fragmentos confirman el dato (sin inventar). Verificación de stock activa (`disponible` viaja al vendedor).
- Clasificación de intención corregida y recuperación por palabras: comparaciones de productos mostrados ya no derivan a `tratamiento` (que solo se activa con un pedido explícito), la segunda pasada trae "Magnesio Glicinato 600 mg" al buscar "glicinato de magnesio", y el extractor reintenta una vez ante fallos transitorios de JSON de Groq.
- Flujo clínico obligatorio (esta sesión): atención tiene ruta propia `tratamiento` → `historial`; producto deriva a `historial` cuando el extractor detecta tratamiento (sin buscar productos) y ya no cambia de fase si hace una pregunta; `flujo.py` incorpora la guarda central que impide llegar a `tratamiento` desde cualquier fase que no sea `historial` y exige el intake validado. `tratamiento` ya está implementado y además vuelve a comprobar el intake antes de consultar.
- Antialucinación de presentación (caso Triple C Advance): en su momento `requiere_web` cubría preguntas de formato; en la ronda actual se retiró (solo dosis/contraindicaciones/modo de uso) y la presentación se maneja con filtro por `nombre_producto`. La consulta a Tavily incluye la pregunta del cliente, el filtro acepta también las primeras palabras del nombre del catálogo (la ficha oficial volvía en inglés y se descartaba) y se piden 2 resultados extra. El vendedor tiene regla dura de no **afirmar ni negar** la presentación: antes inventaba "tabletas sólidas" o "no son efervescentes" y ahora responde con los sobres efervescentes confirmados o dice que no tiene el detalle.
- Comparaciones de variantes, presentaciones y fallos de JSON (caso magnesio glicinato $20/$30): el extractor ya no arrastra dosis al término en comparaciones (usa la familia `"magnesio glicinato"`, con lo que Turso devuelve VITAHEALTH $20 y Natural Factors $30) pero **sí conserva** la concentración cuando el cliente pregunta por una presentación concreta (`"magnesio glicinato 600 mg"`); las columnas de Turso ahora unifican `\u202f`/`\xa0` igual que el término, de modo que la frase exacta encuentra productos con espacios angostos; el fallo `400 json_validate_failed` se reintenta **sin `response_format`** y, si vuelve a fallar, `extraer_termino` devuelve un dict vacío en vez de propagar el 500 (el turno degrada a repregunta); y la repregunta tiene reglas anti-alucinación (no recomienda ni inventa, no repregunta lo ya explicado, `temperature=0.3`). Probado con los casos: comparación $20 vs $30, consulta específica 600 mg, "¿cuál me recomendaría?" tras magnesio, doble fallo JSON simulado y repregunta real.
- Modo de uso bajo pedido explícito ("¿cómo se toma?"): antes el vendedor nunca podía responder porque `como_tomar`/`dosis`/`via_administracion` no viajaban al LLM y el prompt prohibía modos de uso, aunque Turso sí tuviera el dato (caso GLICINATO DE MAGNESIO: "Tomar 2 cápsulas al día con agua, preferiblemente con una comida."). Ahora `producto/vendedor.py` expone `CAMPOS_MEDICOS` y los añade a la vista **solo** cuando el extractor marca `requiere_web`; el prompt obliga a citarlos **literalmente** y solo para el producto exacto (sin mezclar ni recalcular); la web puede confirmar el modo de uso cuando el catálogo no lo trae (se eliminó la contradicción extractor↔vendedor sobre "cómo se consume" y se añadió el ejemplo few-shot "¿cómo se toma?"). La dosis por iniciativa propia sigue prohibida y `contraindicaciones`/`advertencias`/`recomendaciones` siguen sin enviarse nunca. El log del vendedor ahora indica `medicos=True/False`. Segunda pasada (seguimiento "¿a qué hora?"): el prompt obliga a **retomar lo ya dicho** en repreguntas (repetir dosis y modo de la ficha y luego añadir el dato nuevo, con la ficha como fuente principal y la web solo como complemento), en lugar de responder un dato aislado que parezca olvidar lo anterior. Verificado en vivo: "Tomar 2 cápsulas al día con agua, preferiblemente con una comida. Para dormir, lo ideal es tomarlo 30-60 minutos antes de acostarse. El glicinato de magnesio de VITAHEALTH cuesta $20.00 y lo puedes ver aquí https://…".
- Revisión de conversación real (saludo inventado, repregunta ignorada y horario contradictorio): la repregunta ya no ofrece ni inventa opciones (caso "hola" → "la opción con magnesio o la que incluye vitamina"): ante saludos solo devuelve la cortesía sin productos y, si retoma el tema, se limita a lo literal del contexto; el vendedor no repite "¿para qué lo necesitas?" cuando el motivo ya viene del extractor (recomienda la variante que encaja: sueño → glicinato, con precio y enlace) y no contradice datos ya dados (decía 30-60 min y luego 1-2 h); el horario general se presenta separado de la ficha. Verificado en vivo: saludo → "¡Hola! ¿En qué puedo ayudarte hoy?"; "no sé cuál, para el sueño" → recomienda el glicinato sin repreguntar; "¿a qué hora?" → mantiene "2 cápsulas al día con agua, preferiblemente con una comida" + "30 a 60 minutos antes de acostarse" y el enlace.
- Revisión con ficha externa (Arcamia) del VITAHEALTH: se aclaró que la dosis "2 cápsulas al día con agua, preferiblemente con una comida" y "promoviendo un sueño reparador"/"ideal" **sí** vienen de la ficha de la tienda en Turso (no de otras marcas, como sugería el revisor); el "30-60 min antes de dormir" era el único aporte web (genérico). Se endureció el prompt: no confirmar con "sí/no" un uso que la ficha no respalde, no inventar horarios/comidas/repartos ("con una comida" no autoriza "mañana o tarde", "con la cena" ni "como te resulte más cómodo"), y al explicar el modo de uso se envían y citan también `edad_recomendada`/`contraindicaciones`/`advertencias` de la ficha (`CAMPOS_MEDICOS` ampliado); el precio/enlace ya no se repiten en respuestas de dato puntual. Verificado en vivo: "¿cómo debo tomarlo?" → modo de uso + contraindicaciones + advertencias + edad, sin precio/enlace; "¿me tomo las dos antes de dormir?" → "No menciona que se deban tomar antes de dormir"; "¿mañana o después del almuerzo?" → "La ficha no indica si es la mañana o después del almuerzo". **Pendiente de negocio:** la ficha de Turso difiere de la etiqueta de Arcamia (2 vs 1-2 cápsulas; contraindicaciones distintas: Turso habla de insuficiencia renal grave, corazón, hipertensión y medicamentos, y adultos >18; Arcamia de embarazo, insuficiencia renal y menores de 8): la tienda debe decidir cuál es la correcta y actualizar Turso si aplica.
- Ahorro de cuota Groq (revisión de consumo): el extractor pasó a `openai/gpt-oss-120b` (nuevo `GROQ_MODEL_EXTRACCION`; cada modelo tiene su TPD), `Groq(max_retries=0)` evita reintentos ocultos del SDK, `es_limite_diario()` detecta el 429 por tokens/día para no reintentar (extractor) y para responder `MENSAJE_SIN_CUOTA` sin LLM (producto, sin estado previo), y el nuevo estado interno `__salus_estado__` en el historial permite reutilizar el último término/necesidad cuando el extractor falla (con detección local de dato puntual para activar `requiere_web`). Verificado con mocks (sin gastar cuota): 1 sola llamada ante TPD, fallback sin repregunta, estado reemplazable e invisible al contexto, camino normal intacto. Medición: ~6-7k tokens por mensaje de producto → ~30 mensajes/día en el plan gratuito; alternativa definitiva: Dev Tier/pago (~$0.02/día con gpt-oss-20b). **Pendiente de verificar por el usuario:** si sus keys pertenecen a la misma organización (el TPD es por org y rotar no suma cuota). Además, si el vendedor falla (TPD del modelo de diálogo) responde un texto determinista con los datos reales (`_respuesta_sin_llm`): antes la excepción propagaba (500 o solo la frase de transición de atención, con el historial vacío) y el siguiente mensaje perdía el contexto; ahora el turno se conserva y el estado queda guardado. Verificado con mocks (varios productos, uno con `requiere_web`, sin resultados y error genérico).
- Dieta de tokens (medición + optimizaciones): medición real → 69% reglas de prompts, 26% datos DB, 4% contexto, ~400 tok la web; por mensaje ~5,600 tok. Se implementó: (A) extractor omitido en seguimientos claros usando `__salus_estado__` + chequeo local `menciona_producto` contra Turso (sin LLM), con guardas de tratamiento/compra — un "¿a qué hora?" baja de ~5,600 a ~3,200 tok (-44%); y (C) `LIMITE_PRODUCTOS` 8→6 y `descripcion`/`para_que_sirve` truncadas a 200 chars con `…` — el primer mensaje baja a ~4,900 tok (-14%); proyección: ~41-63 turnos/día según mezcla (antes ~35). Verificado con mocks y Turso real (8 casos de mención, skip del extractor, guardas, truncado), Groq: 0 llamadas. La mejora manual de la DB (descripciones concisas, campos médicos completos, marcas limpias) queda recomendada para evitar el respaldo web y mejorar exactitud.
- Regla de enlaces (caso "citrato en polvo de Only Natural"): el vendedor citó la web oficial de la marca con su precio. Se endureció el prompt (prohibido citar/enlazar cualquier sitio que no sea el catálogo; los fragmentos web son solo verificación interna, jamás citados) y se añadió `_filtrar_enlaces` en `producto/vendedor.py`: elimina URLs externas (descarta la oración completa si solo contiene URLs externas) con `WARNING`, y si la respuesta queda vacía responde con datos del catálogo. Verificado con mocks (oración externa descartada, oración mixta, fallback y reglas presentes en el prompt), Groq: 0 llamadas.
- Auditoría de recomendaciones (2026-11): ranking del chat sin prioridad de tienda (relevancia > necesidad > stock > nombre), consolidación de todos los términos de `busqueda`, `buscar_por_necesidad` con exclusión de `ofrecidos` en seguimientos, `disponible` en el vendedor con regla activa, guardas de ficha genérica/claim no respaldado, normalización de estilo (mayúscula por oración, markdown, promesas de carrito) y repregunta con necesidad y sin presentación. Tests en `tests/` (141, `python -B -m unittest discover -s tests -v`). Pendiente: punto 4 (fichas genéricas) y decisión sobre `oculto`.
- Presentación, small talk y latencia (2026-11): detección de cápsulas/tabletas/gotas/jarabe/polvo/sobres/softgels/crema/aceite; filtro por `nombre_producto` (gotas también por `como_tomar`); búsqueda por necesidad+presentación, aviso si no hay stock en la presentación y alternativa indicada; `requiere_web` solo para dosis/contraindicaciones/modo de uso; small talk sin "¡Hola!" y con retoma del tema; consultas de `busqueda` en paralelo (medido: 2.89 s → 1.03 s; turno real 4.37 s).
- Estado persistente y contradicciones (2026-11): se añadió `core/sesion.compactar_historial` (solo texto, últimos 4 turnos, 300 caracteres por mensaje, un único `__salus_estado__`); `app.py` compacta al leer/escribir y en esa ronda subió a `VERSION_SESION = 3` (hoy 4 por el historial clínico). El estado ahora es `{producto_actual: {nombre, slug} | null, necesidad, presentacion, ofrecidos[6], ofrecidos_recientes[2]}` y se guarda en todos los turnos. El vigente se elige por el enlace del vendedor o por ranking, no por la primera mención; `ofrecidos_recientes` resuelve “el gotero” y “el de cápsulas” contra los dos últimos productos. Atención y asesoría pasan solo texto limpio a producto; asesoría conserva el historial/estado devuelto. Se eliminó la guardia que descartaba términos sin respaldo en la ficha y la línea 54 del prompt del extractor. Se eliminaron el validador de oraciones/caracteres, la regeneración y la plantilla de recorte; la brevedad queda como instrucción del prompt y solo se conservan topes duros (enlaces, stock, datos médicos literales). R30: el vigente se fija solo en preguntas de dato; “cada cuánto”, “cada cuántas horas” y “cuántas veces al día” activan `requiere_web`. Tests: 141 (`python -B -m unittest discover -s tests -v`), incluida la secuencia manual simulada, la cookie < 3 KB tras 10 turnos (medida ~1,65 KB), la cookie clínica < 4 KB (medida ~2,4 KB) y los tests de tratamiento/venta/migración.
- Atención y asesoría sin recomendar (2026-11): `core/necesidades.py` detecta necesidad concreta + pedido; atención hace handoff directo a producto antes del LLM y prohíbe en su prompt tés/infusiones/remedios/productos; asesoría solo indaga si no hay necesidad y pasa directo cuando ya existe (mensaje o historial); ambos handoffs devuelven solo la respuesta de producto, sin concatenar la frase previa. Tests nuevos en `tests/test_atencion_asesoria.py` (6).
- Historial clínico implementado (2026-11): `historial/historial.py` reemplaza el esqueleto. Dos modos (`consulta` y `recopilacion`), intake de siete campos en orden (síntomas, duración, edad, embarazo/lactancia, enfermedades, medicamentos, alergias), preguntas con repetición y parser local sin LLM. `historial/sintomas.py` reconoce síntomas contra `enf_sintomas`/`enf_sintoma_alias` con caché de 1 h, normalización sin tildes, expansiones coloquiales y descarte de alias ambiguos; solo ejecuta `SELECT`. Los datos viven en `session['historial_clinico']` (clave propia, nunca en Turso), la fase devuelve `historial=[]` y `VERSION_SESION` subió a 4. La validación mínima (síntomas, edad 1-120 y medicamentos) vuelve a preguntar lo que falte; la guarda central de `flujo.py` exige `intake_validado()` antes de permitir `tratamiento`. Tests nuevos en `tests/test_historial.py` (15): secuencia completa, repetición de mínimos, modos consulta/recopilación, reconocimiento contra la tabla, extracción edad/duración y guarda de `flujo`.
- Tratamiento implementado (2026-11): `tratamiento/tratamiento.py` lee el historial clínico validado y consulta `enf_enfermedades`/`enf_enfermedad_sintoma`/`enf_sintomas` para ordenar hasta 3 enfermedades por `SUM(peso)`. `tratamiento/database.py` trae tratamientos, `tratamiento_productos` unidos a `productos` y `enf_enfermedad_precaucion` con solo `SELECT`. `tratamiento/seguridad.py` aplica un filtro determinista siempre activo (edad, embarazo/lactancia, enfermedades, medicamentos y alergias) que descarta o advierte productos. El plan muestra CIE-10 si existe, todas las precauciones y el aviso profesional; con señales de gravedad o sin coincidencias/productos seguros recomienda acudir a un profesional y no propone productos. `FILTRAR_DISPONIBILIDAD = False` por defecto (oculto=0 y stock>0 al activarlo). Transiciones a `venta` al aceptar y a `producto` al preguntar por un producto concreto (handoff en el mismo turno). El estado `tratamiento_actual` guarda solo un hash de la firma clínica y `presentado`. Tests nuevos en `tests/test_tratamiento.py` (24): acceso, presentación, CIE-10/precauciones, disponibilidad on/off, seguridad por las cinco dimensiones, gravedad, transiciones, permanencia en la fase, SQL de solo lectura y mapeo de tratamientos/productos/precauciones.
- Migración CIE-10 (2026-11): `migracion_cie10.py` agregó `codigo_cie10 TEXT NULL` a `enf_enfermedades` y se ejecutó dos veces para verificar idempotencia (la segunda no hizo cambios). El script comprueba `PRAGMA table_info` y solo ejecuta `ALTER TABLE` si falta; prefiere `TURSO_AUTH_TOKEN` (escritura) y traduce `libsql://` a `https://` para `libsql_client`. Tests en `tests/test_migracion_cie10.py` (3) con un cliente simulado.
- Venta implementada (2026-11): `venta/venta.py` arma el carrito desde la semilla de `tratamiento`/`producto`, permite cambiar cantidades y quitar ítems, pide nombre/teléfono y confirma en un solo `db.batch` transaccional. `venta/precios.py` replica las promos de `producto_categoria` (2x1 con/sin valor, descuento_pct, descuento_fijo, precio_especial; inválidas usan `precio1`). `venta/database.py` crea cliente anónimo, factura `NGAAAAMMDDNNNNN`, PIN y `factura_items` con precio congelado; `venta/whatsapp.py` genera el mensaje y el enlace con el número `593963379526`. `TURSO_TOKEN_ESCRITURA` (o `TURSO_AUTH_TOKEN`) es necesario para escribir; si falla, no se muestra PIN y se pide reintentar. Tests nuevos en `tests/test_venta.py` (33): precios por promo, carrito, nombre/teléfono, checkout simulado, PIN, WhatsApp, errores, afiliado, disponibilidad y entradas desde tratamiento/producto. Total: 141 tests.
- Modo de prueba (2026-12): `core/config.py` lee `MODO_PRUEBA`/`PRUEBA_PRODUCTOS_IDS`/`PRUEBA_ENFERMEDADES_IDS` y `validar_config()` impide arrancar si el modo está activo con alguna lista vacía. Con el modo activo, producto/tratamiento/venta añaden `AND p.id IN (?, …)` con parámetros vinculados, `buscar_enfermedades` limita por `e.id IN (?, …)` y venta descarta con `WARNING` cualquier producto fuera de la lista; el reconocimiento de síntomas no se filtra y la respuesta sin enfermedades compatibles no cambia. Con el modo apagado el comportamiento se mantiene. Tests nuevos en `tests/test_modo_prueba.py` (14); suite completa: 155 tests OK (`python -m unittest discover -s tests -p "test_*.py"`).

**Resueltas en la evaluación de tesis (2026-12):**

- **Correcciones generales aprobadas (2026-12-11):** búsqueda por necesidad con `SINONIMOS_NECESIDAD` y consulta en `descripcion`/`para_que_sirve` (incluye alias español para nombres en inglés); repregunta única con `repregunto`; `venta` reconoce «agrega/añade/suma también X» y «quiero también X»; el vendedor recibe campos médicos y aplica reglas de edad/dosis/medicamentos (`medicos_extra`, `_completar_seguridad`); `consultas.csv` incorpora `revision_manual` y el informe reporta tasa automática y manual.
- **Simulación de pedidos para la evaluación:** `EVAL_SIMULAR_PEDIDO=1` hace que `venta/database.confirmar_pedido` devuelva `NGSIM<AAAAMMDD><NNNNN>` + PIN sin escribir en Turso; el resto del flujo (resumen, WhatsApp y PIN) no cambia. Apagado por defecto.
- **Endpoint de salud:** `GET /api/health` → `{"status":"ok"}` sin Groq; `?deep=1` ejecuta `SELECT 1` contra Turso (200/503 JSON). Exento de rate limit.
- **Panel de logs protegido:** con `LOGS_TOKEN`, `/api/logs` y `/api/logs/clear` exigen token; el frontend lo pide una vez y lo guarda en memoria.
- **Correcciones de robustez detectadas en la evaluación:** `producto.responder` captura cualquier fallo de la búsqueda (Turso caído) y devuelve un mensaje genérico 200 en lugar de propagar un 500; `tratamiento` acepta «continuar/listo/sigamos» después de presentar el plan para pasar a venta; `flujo.despachar` hace handoff `historial → tratamiento` y presenta el plan en el mismo turno en que se completa el intake; `EVAL_LIMITE_CHAT` permite subir el límite de `/api/chat` solo en la instancia local de evaluación.

**Pendientes:**

1. **Fases implementadas; pendiente de negocio:** `historial`, `tratamiento` y `venta` ya tienen lógica completa. `venta` replica el checkout híbrido de WhatsApp, no una pasarela de pago; cualquier cambio de método de pago/confirmación debe definirse con el negocio. El token de escritura (`TURSO_AUTH_TOKEN`) debe configurarse en Render para que la confirmación funcione.
2. **Tests parciales:** `tests/` cubre producto (ranking, presentación, seguimientos, stock, `requiere_web`, small talk, latencia, normalización, vendedor, repregunta, estado compacto y secuencia manual), atención/asesoría, historial clínico, tratamiento (disponibilidad/seguridad/gravedad/transiciones), venta (precios/promos, carrito, checkout, PIN, WhatsApp, errores, afiliado, disponibilidad y entradas), migración CIE-10 y la guarda de `flujo.despachar`, con mocks/SQLite y una prueba de catálogo real; falta un pipeline de CI. Acción sugerida: ampliar los contratos con mocks de Groq/Turso y automatizar la ejecución en cada push.
3. **Fallback 429 sin backoff exponencial:** se espera un `time.sleep(2)` fijo por key. Es aceptable en la capa gratuita, pero un backoff creciente sería más robusto.
4. **Panel de logs (resuelto en 2026-12 con `LOGS_TOKEN`):** `/api/logs` y `/api/logs/clear` exigen `?token=` o `X-Logs-Token` cuando la variable está definida; el panel del frontend pide el token una vez y lo conserva en memoria. Si `LOGS_TOKEN` no se define, el panel sigue abierto para desarrollo. **Acción de despliegue:** definir `LOGS_TOKEN` en Render antes de abrir el chat al público.
5. **Verificación web perfeccionable:** el filtro de `buscador.py` exige que todas las palabras del término aparezcan en el resultado, pero no puntúa la fuente; si aparecen fragmentos ambiguos, conviene priorizar dominios oficiales (`naturesgreenec.com`, marca) y revisar `UMBRAL_APROXIMADO` con casos reales. Acción sugerida: anotar falsos positivos desde los logs (`Web | descartados…`) y ajustar.
6. **Fichas genéricas (punto 4, pendiente de aprobación):** `enrich_products.py` acepta fichas de marketing ("calma y el equilibrio", "bienestar general") con confianza media/alta y marca `info_completada = 1`; no se modificó en esta sesión. El chat ya neutraliza los claims de esas fichas, pero la data sigue siendo genérica. Acción sugerida: validar especificidad, re-enriquecer ids 230, 307, 419, 563 y 786, y revisar 964/965 (Nervo Stres: antioxidante, no estrés emocional).
7. **Decisión sobre `oculto`:** el chat consulta también `oculto = 1` (filtro retirado a pedido del negocio). Falta que el usuario decida si se mantiene así o se restaura el filtro; en las pruebas, **16 de 21 resultados únicos tenían `oculto = 1`**.

---

## ⚠️ DIRECTIVA OBLIGATORIA DE MANTENIMIENTO DE DOCUMENTACIÓN

> [!IMPORTANT]
> **REGLA PERMANENTE DEL PROYECTO:**
>
> **Actualización obligatoria por cambios:** cada vez que se realice cualquier modificación, refactorización o ampliación en el proyecto (por ejemplo: cambios en prompts o en la máquina de fases, nuevas rutas o funciones, reorganización de archivos/carpetas, cambios en la consulta a Turso o en el contrato JSON de los endpoints), es **estrictamente obligatorio actualizar este archivo `DOCUMENTACION.md`**. Ningún cambio de código o arquitectura se considerará finalizado sin haber reflejado sus nuevos conceptos, funciones, esquemas o parámetros en esta documentación.
>
> **Corrección oportunista de inconsistencias:** si durante la implementación de un cambio encuentras explicaciones confusas, desactualizadas o incorrectas en la documentación directamente relacionada con lo que estás tocando, corrígelas en ese mismo momento. No realices auditorías completas del archivo para evitar consumo innecesario de tokens; únicamente subsana los errores puntuales que encuentres al paso.
>
> *"Con la idea de que la IA no tenga que revisar todo el proyecto, sino solo la documentación."*
