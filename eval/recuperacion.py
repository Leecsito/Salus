"""
recuperacion.py — Capacidad de recuperación (ISO/IEC 25010, Fase 3.3).

a) Reinicio del servidor: 10 repeticiones. Se mata/relanza la instancia local y
   se mide el tiempo desde el lanzamiento hasta la primera respuesta 200 de
   /api/health y de /api/chat.
b) Corte de Turso sin reiniciar la app: la app apunta a un proxy HTTP local que
   reenvía a Turso. Se apaga el proxy (Turso inaccesible), se mide la respuesta
   de degradación y, al restaurarlo, el tiempo hasta la primera respuesta
   correcta. 10 repeticiones.

El LLM se mockea (GROQ_BASE_URL) para aislar el arranque/la base de datos y no
gastar cuota real de Groq. Salida: eval/resultados/recuperacion.csv.
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import httpx

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from eval.comun import (  # noqa: E402
    DIR_RESULTADOS, HOST, agregar_fila, asegurar_dirs, detener_servidor,
    escribir_csv, esperar_servidor, lanzar_servidor, normalizar, peticion_chat,
)
from eval.mock_groq import detener_mock, iniciar_mock  # noqa: E402

RUTA = DIR_RESULTADOS / "recuperacion.csv"
CAMPOS = ["caso", "repeticion", "t_health_s", "t_chat_s", "t_caida_s",
          "t_recuperacion_s", "ok", "detalle"]

PUERTO_APP = 8050
PUERTO_PROXY = 8051


class ProxyTurso(BaseHTTPRequestHandler):
    """Reenvía POST /v2/pipeline al Turso real (HTTP → HTTPS)."""

    destino = ""

    def do_POST(self):  # noqa: N802
        largo = int(self.headers.get("Content-Length") or 0)
        cuerpo = self.rfile.read(largo)
        cabeceras = {
            k: v for k, v in self.headers.items()
            if k.lower() not in {"host", "content-length", "connection"}
        }
        try:
            respuesta = httpx.post(
                self.destino + self.path, content=cuerpo, headers=cabeceras,
                timeout=30.0)
            contenido = respuesta.content
            self.send_response(respuesta.status_code)
            self.send_header("Content-Type",
                             respuesta.headers.get("Content-Type", "application/json"))
            self.send_header("Content-Length", str(len(contenido)))
            self.end_headers()
            self.wfile.write(contenido)
        except Exception:
            self.send_error(502, "proxy Turso no disponible")

    def log_message(self, formato, *args):
        return


def _destino_turso() -> str:
    url = os.environ.get("TURSO_URL", "")
    partes = urlparse(url)
    if not partes.scheme or not partes.netloc:
        raise RuntimeError("TURSO_URL inválida para el proxy de recuperación")
    return f"{partes.scheme}://{partes.netloc}"


def _iniciar_proxy(puerto: int, destino: str):
    handler = type("HandlerProxyTurso", (ProxyTurso,), {"destino": destino})
    servidor = ThreadingHTTPServer((HOST, puerto), handler)
    servidor.daemon_threads = True
    hilo = threading.Thread(target=servidor.serve_forever, daemon=True)
    hilo.start()
    return servidor, hilo


def _detener_proxy(servidor) -> None:
    if servidor is not None:
        servidor.shutdown()
        servidor.server_close()


def _correcto(resultado: dict) -> bool:
    return (resultado.get("http_status") == 200
            and "omega" in normalizar(resultado.get("respuesta")))


def probar_reinicio(repeticiones: int, mock_url: str) -> list[dict]:
    filas = []
    ruta_log = DIR_RESULTADOS / "servidor_recuperacion_reinicio.log"
    for repeticion in range(1, repeticiones + 1):
        proceso = archivo = None
        try:
            inicio = time.perf_counter()
            proceso, archivo, base_url = lanzar_servidor(
                PUERTO_APP, ruta_log,
                extra_env={"GROQ_BASE_URL": mock_url, "GROQ_API_KEYS": "gsk_mock"})
            esperar_servidor(base_url, proceso, ruta_log, timeout=120)
            t_health = round(time.perf_counter() - inicio, 3)
            cliente = httpx.Client(follow_redirects=True)
            try:
                chat = peticion_chat(cliente, base_url, "Hola")
            finally:
                cliente.close()
            t_chat = round(time.perf_counter() - inicio, 3)
            ok = chat["http_status"] == 200 and bool(chat["respuesta"])
            fila = {
                "caso": "reinicio_servidor", "repeticion": repeticion,
                "t_health_s": t_health, "t_chat_s": t_chat,
                "t_caida_s": "", "t_recuperacion_s": "",
                "ok": int(ok),
                "detalle": f"chat_status={chat['http_status']} "
                           f"chat={chat['respuesta'][:100]!r}",
            }
        except Exception as e:
            fila = {
                "caso": "reinicio_servidor", "repeticion": repeticion,
                "t_health_s": "", "t_chat_s": "", "t_caida_s": "",
                "t_recuperacion_s": "", "ok": 0,
                "detalle": f"error={type(e).__name__}: {e}",
            }
        finally:
            detener_servidor(proceso, archivo)
        filas.append(fila)
        agregar_fila(RUTA, CAMPOS, fila)
        print(f"  reinicio {repeticion}/{repeticiones}: health={fila['t_health_s']}s "
              f"chat={fila['t_chat_s']}s {'OK' if fila['ok'] else 'FALLO'}")
        time.sleep(1.0)
    return filas


def probar_turso(repeticiones: int, mock_url: str) -> list[dict]:
    filas = []
    destino = _destino_turso()
    ruta_log = DIR_RESULTADOS / "servidor_recuperacion_turso.log"
    proxy, _ = _iniciar_proxy(PUERTO_PROXY, destino)
    proceso = archivo = None
    try:
        proceso, archivo, base_url = lanzar_servidor(
            PUERTO_APP, ruta_log,
            extra_env={
                "GROQ_BASE_URL": mock_url,
                "GROQ_API_KEYS": "gsk_mock",
                "TURSO_URL": f"http://{HOST}:{PUERTO_PROXY}",
            })
        esperar_servidor(base_url, proceso, ruta_log, timeout=120)
        cliente = httpx.Client(follow_redirects=True, timeout=60.0)
        try:
            peticion_chat(cliente, base_url, "Hola")
            calentamiento = peticion_chat(cliente, base_url, "¿Tienen omega 3?")
            if not _correcto(calentamiento):
                print(f"  [aviso] calentamiento sin omega: "
                      f"{calentamiento['respuesta'][:160]!r}")

            for repeticion in range(1, repeticiones + 1):
                _detener_proxy(proxy)
                proxy = None
                time.sleep(0.2)
                inicio_caida = time.perf_counter()
                caida = peticion_chat(cliente, base_url, "¿Tienen omega 3?")
                t_caida = round(time.perf_counter() - inicio_caida, 3)
                respuesta_caida = caida.get("respuesta") or ""
                ok_caida = (caida["http_status"] == 200
                            and bool(respuesta_caida.strip())
                            and not _correcto(caida))

                inicio_restauracion = time.perf_counter()
                proxy, _ = _iniciar_proxy(PUERTO_PROXY, destino)
                t_recuperacion = None
                recuperado = None
                limite = time.time() + 60
                while time.time() < limite:
                    recuperado = peticion_chat(cliente, base_url, "¿Tienen omega 3?")
                    if _correcto(recuperado):
                        t_recuperacion = round(
                            time.perf_counter() - inicio_restauracion, 3)
                        break
                    time.sleep(0.25)
                ok = ok_caida and t_recuperacion is not None
                fila = {
                    "caso": "corte_turso_proxy", "repeticion": repeticion,
                    "t_health_s": "", "t_chat_s": "",
                    "t_caida_s": t_caida,
                    "t_recuperacion_s": t_recuperacion if t_recuperacion else "",
                    "ok": int(ok),
                    "detalle": (f"caida_status={caida['http_status']} "
                                f"caida={respuesta_caida[:100]!r} "
                                f"recuperado={bool(t_recuperacion)}"),
                }
                filas.append(fila)
                agregar_fila(RUTA, CAMPOS, fila)
                print(f"  turso {repeticion}/{repeticiones}: "
                      f"caida={t_caida}s recuperacion={t_recuperacion}s "
                      f"{'OK' if ok else 'FALLO'}")
        finally:
            cliente.close()
    finally:
        detener_servidor(proceso, archivo)
        _detener_proxy(proxy)
    return filas


def main() -> int:
    parser = argparse.ArgumentParser(description="Recuperación SALUS")
    parser.add_argument("--repeticiones", type=int, default=10)
    args = parser.parse_args()

    asegurar_dirs()
    escribir_csv(RUTA, CAMPOS, [])
    mock, _, mock_url = iniciar_mock("ok")
    try:
        print("a) Reinicio del servidor")
        probar_reinicio(args.repeticiones, mock_url)
        print("b) Corte y restauración de Turso (proxy, sin reiniciar la app)")
        probar_turso(args.repeticiones, mock_url)
    finally:
        detener_mock(mock)
    print("Listo: eval/resultados/recuperacion.csv")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
