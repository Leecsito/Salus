"""
config.py — Configuración centralizada del proyecto SALUS (core).

Este es el ÚNICO lugar donde se leen las variables de entorno.
Todos los demás módulos importan desde aquí:

    from core.config import API_KEYS, TURSO_URL, TURSO_TOKEN

Para desarrollo local: crea un archivo .env en la raíz del proyecto (ver .env.example).
Para producción (Render): define las variables en el dashboard de Render → Environment.
"""
import logging
import os
from dotenv import load_dotenv

load_dotenv()  # No hace nada en producción (Render inyecta las vars directamente)

logger = logging.getLogger("salus.config")


def _leer_bool(nombre: str, defecto: bool = False) -> bool:
    """Lee un booleano de entorno; acepta 1, true y sí (sin distinguir mayúsculas)."""
    valor = os.environ.get(nombre)
    if valor is None:
        return defecto
    return valor.strip().lower() in {"1", "true", "sí", "si"}


def _leer_ids(nombre: str) -> list[int]:
    """Lee una lista de IDs enteros separados por coma, sin duplicados."""
    ids = []
    vistos = set()
    for parte in os.environ.get(nombre, "").split(","):
        parte = parte.strip()
        if not parte:
            continue
        try:
            numero = int(parte)
        except ValueError:
            continue
        if numero not in vistos:
            ids.append(numero)
            vistos.add(numero)
    return ids


# ── Modo de prueba ────────────────────────────────────────────────────────────
# Limita el catálogo y las enfermedades a un conjunto controlado de IDs.
MODO_PRUEBA: bool = _leer_bool("MODO_PRUEBA")
PRUEBA_PRODUCTOS_IDS: list[int] = _leer_ids("PRUEBA_PRODUCTOS_IDS")
PRUEBA_ENFERMEDADES_IDS: list[int] = _leer_ids("PRUEBA_ENFERMEDADES_IDS")

# ── Groq ──────────────────────────────────────────────────────────────────────
# Múltiples keys separadas por coma: "key1,key2,key3"
_raw_keys = os.environ.get("GROQ_API_KEYS", "")
API_KEYS: list[str] = [k.strip() for k in _raw_keys.split(",") if k.strip()]

# Modelo usado en todo el proyecto (se puede cambiar sin tocar código con GROQ_MODEL)
MODELO: str = os.environ.get("GROQ_MODEL", "openai/gpt-oss-20b")

# Modelo del extractor (producto/extractor.py). Separado para repartir la cuota
# diaria de tokens: cada modelo tiene su propio TPD en Groq (default: 120b).
MODELO_EXTRACCION: str = os.environ.get("GROQ_MODEL_EXTRACCION", "openai/gpt-oss-120b")

# ── Producto ──────────────────────────────────────────────────────────────────
# Turnos recientes que se pasan como contexto al extractor y al vendedor
HISTORIAL_TURNOS: int = int(os.environ.get("HISTORIAL_TURNOS", "4"))
# Máximo de productos que devuelve Turso y recibe el vendedor (dieta de tokens)
LIMITE_PRODUCTOS: int = int(os.environ.get("LIMITE_PRODUCTOS", "6"))

# ── Búsqueda web (Tavily) ─────────────────────────────────────────────────────
# Respaldo cuando la DB no alcanza (dato puntual o 0 resultados). Sin key se omite.
TAVILY_API_KEY: str = os.environ.get("TAVILY_API_KEY", "")
# Resultados que se piden a Tavily por consulta
WEB_MAX_RESULTADOS: int = int(os.environ.get("WEB_MAX_RESULTADOS", "4"))
# Caché en memoria de consultas repetidas: TTL en segundos y máximo de entradas
WEB_CACHE_TTL: int = int(os.environ.get("WEB_CACHE_TTL", "21600"))  # 6 horas
WEB_CACHE_MAX: int = int(os.environ.get("WEB_CACHE_MAX", "200"))

# ── Turso ─────────────────────────────────────────────────────────────────────
TURSO_URL: str = os.environ.get("TURSO_URL", "")
TURSO_TOKEN: str = os.environ.get("TURSO_TOKEN", "")
# Token de escritura para la fase venta. Si no se define, cae al token normal;
# con un token de solo lectura la venta falla de forma segura (sin PIN).
TURSO_TOKEN_ESCRITURA: str = (os.environ.get("TURSO_AUTH_TOKEN")
                              or os.environ.get("TURSO_TOKEN_ESCRITURA")
                              or TURSO_TOKEN)

# ── Evaluación de tesis (Fase 6) ──────────────────────────────────────────────
# Simula la confirmación de pedidos: no escribe en Turso y devuelve un ID
# NGSIM + fecha + secuencia. Solo para la evaluación; apagado por defecto.
EVAL_SIMULAR_PEDIDO: bool = _leer_bool("EVAL_SIMULAR_PEDIDO")
# Límite de /api/chat. En producción se mantiene 30/min y 500/día; las pruebas
# de tolerancia levantan el límite de la instancia local con EVAL_LIMITE_CHAT
# para no confundir el 429 del limitador con el 429 de Groq.
LIMITE_CHAT: str = os.environ.get("EVAL_LIMITE_CHAT", "30 per minute;500 per day")
# Token opcional para /api/logs y /api/logs/clear. Si está vacío, el panel
# sigue abierto como antes (comportamiento de desarrollo).
LOGS_TOKEN: str = os.environ.get("LOGS_TOKEN", "")
# Base URL alternativa del SDK de Groq. Solo se usa en las pruebas de
# tolerancia a fallos para apuntar a un mock local; vacío = API oficial.
GROQ_BASE_URL: str = os.environ.get("GROQ_BASE_URL", "")

# ── Proveedor LLM (Groq u Ollama local) ─────────────────────────────────────
# groq = API de Groq con rotación de keys (comportamiento de producción).
# ollama = API compatible con OpenAI en local, para desarrollo sin gastar TPD.
LLM_PROVIDER: str = os.environ.get("LLM_PROVIDER", "groq").strip().lower()
OLLAMA_URL: str = os.environ.get("OLLAMA_URL", "http://localhost:11434/v1").rstrip("/")
OLLAMA_MODELO_DIALOGO: str = os.environ.get(
    "OLLAMA_MODELO_DIALOGO", "qwen2.5:7b").strip()
OLLAMA_MODELO_EXTRACTOR: str = os.environ.get(
    "OLLAMA_MODELO_EXTRACTOR", OLLAMA_MODELO_DIALOGO).strip()
OLLAMA_TIMEOUT: float = float(os.environ.get("OLLAMA_TIMEOUT", "120"))

# ── Base de conocimiento de condiciones (KB) ────────────────────────────────
# Búsqueda por alias → condición → productos. Se puede apagar para comparar con
# la búsqueda anterior por ficha (KB_BUSQUEDA=0).
KB_BUSQUEDA: bool = _leer_bool("KB_BUSQUEDA", True)
# El chat puede recomendar productos ocultos de la tienda (decisión de negocio
# documentada en producto/database.py). Con KB_INCLUIR_OCULTOS=0 se excluyen,
# por si el negocio decide que la KB solo ofrezca productos visibles.
KB_INCLUIR_OCULTOS: bool = _leer_bool("KB_INCLUIR_OCULTOS", True)

# Productos retirados: nunca se muestran, recomiendan ni venden, aunque
# KB_INCLUIR_OCULTOS=1. Se identifican por ID y, como respaldo, por nombre.
PRODUCTOS_BLOQUEADOS: list[int] = _leer_ids("PRODUCTOS_BLOQUEADOS") or [1096]
PRODUCTOS_BLOQUEADOS_NOMBRES: tuple[str, ...] = tuple(
    n.strip().lower() for n in
    os.environ.get("PRODUCTOS_BLOQUEADOS_NOMBRES", "alcanfor").split(",")
    if n.strip()
)

# ── Flask ─────────────────────────────────────────────────────────────────────
# Sin default inseguro: es obligatoria (ver validar_config).
SECRET_KEY: str = os.environ.get("SECRET_KEY", "")

# ── Validación al arrancar ────────────────────────────────────────────────────
def validar_config():
    """Lanza un error claro si faltan variables críticas."""
    errores = []
    if LLM_PROVIDER not in ("groq", "ollama"):
        errores.append("LLM_PROVIDER debe ser 'groq' u 'ollama'.")
    if LLM_PROVIDER == "groq" and not API_KEYS:
        errores.append("GROQ_API_KEYS no está definida o está vacía.")
    if LLM_PROVIDER == "ollama":
        if not OLLAMA_URL:
            errores.append("OLLAMA_URL no está definida.")
        if not OLLAMA_MODELO_DIALOGO:
            errores.append("OLLAMA_MODELO_DIALOGO no está definido.")
        if not OLLAMA_MODELO_EXTRACTOR:
            errores.append("OLLAMA_MODELO_EXTRACTOR no está definido.")
    if not TURSO_URL:
        errores.append("TURSO_URL no está definida.")
    if not TURSO_TOKEN:
        errores.append("TURSO_TOKEN no está definida.")
    if not SECRET_KEY:
        errores.append("SECRET_KEY no está definida (genera una aleatoria, ver .env.example).")
    if MODO_PRUEBA:
        if not PRUEBA_PRODUCTOS_IDS:
            errores.append("MODO_PRUEBA está activo pero PRUEBA_PRODUCTOS_IDS está vacía.")
        if not PRUEBA_ENFERMEDADES_IDS:
            errores.append("MODO_PRUEBA está activo pero PRUEBA_ENFERMEDADES_IDS está vacía.")
    if errores:
        raise EnvironmentError(
            "Faltan variables de entorno requeridas:\n" + "\n".join(f"  - {e}" for e in errores)
        )
    if MODO_PRUEBA:
        logger.info("MODO_PRUEBA activo: %d productos, %d enfermedades",
                    len(PRUEBA_PRODUCTOS_IDS), len(PRUEBA_ENFERMEDADES_IDS))
