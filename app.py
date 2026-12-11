from flask import Flask, render_template, request, jsonify, session
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from werkzeug.exceptions import HTTPException
import asyncio
import hmac
import logging
import os
import time

from core.config import (SECRET_KEY, LOGS_TOKEN, LIMITE_CHAT, MODO_PRUEBA,
                         KB_BUSQUEDA, EVAL_SIMULAR_PEDIDO, validar_config)
from core.logs import buffer_logs, configurar_logging, recortar
from core.salud import ping_turso
from core.sesion import compactar_historial
import flujo

configurar_logging()
logger = logging.getLogger("salus.app")

# Falla al arrancar si faltan variables críticas (mejor que fallar en la primera petición)
try:
    validar_config()
except EnvironmentError as e:
    logger.error("Configuración incompleta:\n%s", e)
    raise

app = Flask(__name__)
app.secret_key = SECRET_KEY

# Cookies de sesión: no accesibles por JS y solo por HTTPS en producción (Render)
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

def _sesion_valida() -> bool:
    return session.get('_v') == VERSION_SESION

def _iniciar_sesion():
    session.clear()
    session['fase'] = flujo.FASE_INICIAL
    session['historial'] = []
    session['_v'] = VERSION_SESION


def _logs_autorizado() -> bool:
    """Si LOGS_TOKEN está definido, exige ?token= o X-Logs-Token."""
    if not LOGS_TOKEN:
        return True
    enviado = (request.args.get("token")
               or request.headers.get("X-Logs-Token")
               or "")
    return hmac.compare_digest(enviado.encode("utf-8"),
                               str(LOGS_TOKEN).encode("utf-8"))

# ── Handlers globales de error: SIEMPRE devuelven JSON, nunca HTML ──────────
@app.errorhandler(404)
def not_found(e):
    return jsonify({"respuesta": "Ruta no encontrada."}), 404

@app.errorhandler(429)
def rate_limit(e):
    return jsonify({"respuesta": "Estás enviando mensajes muy rápido. Espera un momento e intenta de nuevo."}), 429

@app.errorhandler(500)
def server_error(e):
    return jsonify({"respuesta": "Error interno del servidor."}), 500

@app.errorhandler(Exception)
def unhandled_exception(e):
    if isinstance(e, HTTPException):
        return jsonify({"respuesta": f"Error {e.code}: {e.name}"}), e.code
    logger.error("Excepción no manejada: %s", e, exc_info=True)
    return jsonify({"respuesta": "Error inesperado. Intenta de nuevo."}), 500
# ─────────────────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    if not _sesion_valida():
        _iniciar_sesion()
    return render_template("index.html")

@app.route("/api/health")
@limiter.exempt
def health():
    """
    Endpoint de salud para Render/monitores. No llama a Groq.
    Sin `deep`: responde de inmediato. Con `?deep=1`: SELECT 1 a Turso.
    """
    if request.args.get("deep", "").strip().lower() in {"1", "true", "si", "sí"}:
        try:
            asyncio.run(ping_turso())
        except Exception as e:
            logger.warning("Health deep | Turso no responde: %s", e)
            return jsonify({"status": "degradado", "turso": "error"}), 503
        return jsonify({"status": "ok", "turso": "ok",
                        "modo_prueba": MODO_PRUEBA,
                        "kb_busqueda": KB_BUSQUEDA,
                        "eval_simular_pedido": EVAL_SIMULAR_PEDIDO})
    return jsonify({"status": "ok",
                    "modo_prueba": MODO_PRUEBA,
                    "kb_busqueda": KB_BUSQUEDA,
                    "eval_simular_pedido": EVAL_SIMULAR_PEDIDO})

@app.route("/api/chat", methods=["POST"])
@limiter.limit(LIMITE_CHAT)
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


@app.route("/api/logs")
@limiter.limit("60 per minute")
def ver_logs():
    """Expone las últimas entradas del buffer de logs para el panel de depuración."""
    if not _logs_autorizado():
        logger.warning("Acceso a /api/logs rechazado: token inválido o ausente")
        return jsonify({"respuesta": "Token de logs requerido o inválido."}), 401
    limite_arg = request.args.get("limit", "100")
    limite = int(limite_arg) if limite_arg.isdigit() else 100
    limite = max(1, min(limite, 500))
    return jsonify({"logs": buffer_logs.ultimas(limite)})


@app.route("/api/logs/clear", methods=["POST"])
@limiter.limit("10 per minute")
def limpiar_logs():
    """Vacía el buffer de logs del servidor (botón Limpiar del panel)."""
    if not _logs_autorizado():
        logger.warning("Acceso a /api/logs/clear rechazado: token inválido o ausente")
        return jsonify({"respuesta": "Token de logs requerido o inválido."}), 401
    logger.info("🧹 Buffer de logs vaciado por el usuario")
    buffer_logs.limpiar()
    return jsonify({"status": "ok"})


@app.route("/api/reset", methods=["POST"])
def reset():
    logger.info("↺ Sesión reiniciada por el usuario")
    session.clear()
    return jsonify({"status": "ok"})


if __name__ == "__main__":
    app.run(debug=True, port=5000)
