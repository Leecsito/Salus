"""
mock_groq.py — Mock local mínimo de la API de Groq para pruebas de fiabilidad.

Se usa solo en `tolerancia.py` y `recuperacion.py` para aislar la falla que se
quiere medir (429, Tavily, Turso) sin gastar la cuota real de Groq. El SDK apunta
aquí con `GROQ_BASE_URL` (variable de evaluación, apagada en producción).

Modos:
- "ok": responde JSON válido (si el request pide JSON) o texto útil.
- "429": responde 429 con el formato de error de Groq.
"""
from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_JSON_BASE = {
    "intencion": "producto",
    "respuesta": "Claro, revisemos el catálogo.",
    "estado": "producto_encontrado",
    "necesidad": "",
    "requiere_web": True,
    "busqueda": [],
    "fallo": False,
    "limite_diario": False,
}


_CLAVES = {
    "biogastrin": "Biogastrin Jarabe",
    "colageno": "Colageno",
    "colágeno": "Colageno",
    "omega": "Omega 3 2400 mg 100 Soft",
}


def _buscar_termino(texto: str) -> str:
    minusculas = (texto or "").lower()
    for clave, termino in _CLAVES.items():
        if clave in minusculas:
            return termino
    return ""


def _termino(mensajes: list) -> str:
    """Término sintético a partir del mensaje o del prompt del vendedor."""
    for mensaje in reversed(mensajes or []):
        if mensaje.get("role") == "user":
            termino = _buscar_termino(mensaje.get("content"))
            if termino:
                return termino
    texto = " ".join(str(m.get("content") or "") for m in (mensajes or []))
    coincidencia = re.search(r'Producto buscado:\s*"([^"]+)"', texto)
    if coincidencia:
        termino = _buscar_termino(coincidencia.group(1))
        if termino:
            return termino
    coincidencia = re.search(r'El cliente acaba de decir:\s*"([^"]+)"', texto)
    if coincidencia:
        termino = _buscar_termino(coincidencia.group(1))
        if termino:
            return termino
    return _buscar_termino(texto) or "producto"



class _Handler(BaseHTTPRequestHandler):
    modo = "ok"

    def do_POST(self):  # noqa: N802 (API de http.server)
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self.send_error(404)
            return
        largo = int(self.headers.get("Content-Length") or 0)
        cuerpo = self.rfile.read(largo)
        if self.modo == "429":
            self._responder(429, {
                "error": {
                    "message": "Rate limit reached for requests",
                    "type": "rate_limit_exceeded",
                    "code": "rate_limit_exceeded",
                }
            })
            return
        try:
            datos = json.loads(cuerpo or b"{}")
        except ValueError:
            datos = {}
        termino = _termino(datos.get("messages"))
        if datos.get("response_format"):
            contenido = json.dumps(
                {**_JSON_BASE, "termino": termino,
                 "producto_sugerido": termino,
                 "busqueda": [termino] if termino != "producto" else []},
                ensure_ascii=False)
        else:
            contenido = (f"Tenemos {termino.title()} en el catálogo y el modo "
                         f"de uso está en la ficha del producto.")
        self._responder(200, {
            "id": "mock-groq",
            "object": "chat.completion",
            "created": 0,
            "model": datos.get("model", "mock"),
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": contenido},
                "finish_reason": "stop",
            }],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1,
                      "total_tokens": 2},
        })

    def _responder(self, estado: int, payload: dict) -> None:
        cuerpo = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(estado)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def log_message(self, formato, *args):  # silencia el log del mock
        return


def iniciar_mock(modo: str = "ok", puerto: int = 0):
    """Arranca el mock. Devuelve (servidor, hilo, base_url)."""
    handler = type(f"Handler_{modo}", (_Handler,), {"modo": modo})
    servidor = ThreadingHTTPServer(("127.0.0.1", puerto), handler)
    servidor.daemon_threads = True
    hilo = threading.Thread(target=servidor.serve_forever, daemon=True)
    hilo.start()
    return servidor, hilo, f"http://127.0.0.1:{servidor.server_address[1]}/v1"


def detener_mock(servidor) -> None:
    if servidor is not None:
        servidor.shutdown()
        servidor.server_close()
