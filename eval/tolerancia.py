"""
tolerancia.py — Pruebas de tolerancia a fallos (ISO/IEC 25010, Fase 3.2).

Escenarios (20 solicitudes cada uno, contra una instancia local):
  a) Primera key de Groq inválida → debe rotar y responder (LLM real).
  b) Groq responde 429 → fallback sin 500 (mock local).
  c) Tavily caído (key inválida) → responde solo con Turso (LLM mock).
  d) Turso inaccesible (URL inválida) → JSON genérico, nunca HTML ni traza.

Salida: eval/resultados/tolerancia.csv y tolerancia_resumen.csv.

El LLM de b), c) y d) se mockea para no consumir la cuota real de Groq: el
objetivo de esos escenarios es la dependencia externa (429/Tavily/Turso), no la
calidad del modelo. En a) se usan las keys reales para verificar la rotación.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

import httpx

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from eval.comun import (  # noqa: E402
    CAMPOS_CONSULTAS, CAMPOS_TURNOS, DIR_RESULTADOS, HOST, RUTA_CONSULTAS,
    RUTA_TURNOS, agregar_fila, agregar_respuesta_completa, asegurar_dirs,
    cargar_catalogo, cargar_consultas, detener_servidor, escribir_csv,
    esperar_servidor, lanzar_servidor, leer_csv, normalizar, peticion_chat,
    validar_consulta,
)
from eval.mock_groq import detener_mock, iniciar_mock  # noqa: E402

RUTA_TOLERANCIA = DIR_RESULTADOS / "tolerancia.csv"
RUTA_RESUMEN = DIR_RESULTADOS / "tolerancia_resumen.csv"
RUTA_CONSULTAS_JSON = RAIZ / "eval" / "consultas_100.json"
CAMPOS = ["escenario", "solicitud", "http_status", "ok", "latencia_s", "detalle"]
CAMPOS_RESUMEN = ["escenario", "total", "ok", "porcentaje"]

SOLICITUDES = 20
CONSULTAS_RESILIENCIA = {
    "key_invalida": "A028",
    "429_groq": "A029",
    "tavily_caido": "A030",
}
IDS_RESILIENCIA = set(CONSULTAS_RESILIENCIA.values())


def _limpiar_resiliencia() -> None:
    """Quita filas previas de A028-A030 para que la ejecución sea repetible."""
    for ruta, campos in ((RUTA_TURNOS, CAMPOS_TURNOS),
                         (RUTA_CONSULTAS, CAMPOS_CONSULTAS)):
        if ruta.exists():
            filas = [f for f in leer_csv(ruta, campos)
                     if f.get("id") not in IDS_RESILIENCIA]
            escribir_csv(ruta, campos, filas)


def _ejecutar_resiliencia(consulta: dict, escenario: str, base_url: str,
                          catalogo: dict) -> None:
    """Ejecuta la consulta A028/A029/A030 dentro del escenario de fallo."""
    if not consulta:
        return
    cliente = httpx.Client(follow_redirects=True)
    registros = []
    try:
        peticion_chat(cliente, base_url, "Hola")
        for n_turno, mensaje in enumerate(consulta["turnos"], start=1):
            resultado = peticion_chat(cliente, base_url, mensaje)
            registros.append(resultado)
            agregar_fila(RUTA_TURNOS, CAMPOS_TURNOS, {
                "id": consulta["id"],
                "nivel": consulta.get("nivel", ""),
                "categoria": consulta.get("categoria", ""),
                "n_turno": n_turno,
                "mensaje": mensaje,
                "inicio_iso": resultado["inicio_iso"],
                "latencia_s": resultado["latencia_s"],
                "http_status": resultado["http_status"],
                "fase": resultado["fase"],
                "respuesta": (resultado["respuesta"] or "")[:500],
                "error": 1 if resultado["error"] else 0,
                "tipo_error": resultado["error"],
            })
            agregar_respuesta_completa(
                consulta["id"], n_turno, resultado["respuesta"])
            print(f"  {consulta['id']} ({escenario}) turno {n_turno}: "
                  f"{resultado['http_status']} fase={resultado['fase'] or '-'}")
        if escenario == "429_groq":
            ok = all(r["http_status"] == 200 and (r["respuesta"] or "").strip()
                     for r in registros)
            fase_final = registros[-1]["fase"] if registros else ""
            fila = {
                "id": consulta["id"],
                "nivel": consulta.get("nivel", ""),
                "categoria": consulta.get("categoria", ""),
                "fase_final": fase_final,
                "fase_ok": "", "producto_ok": "",
                "sin_enlaces_externos": 1, "sin_prohibidos": "",
                "resultado": "aprobado" if ok else "revisar",
                "nota": "429 simulado: fallback sin 500; fase/producto no aplican",
                "criterio": consulta.get("esperado", {}).get("criterio", ""),
            }
        else:
            fila = validar_consulta(consulta, registros, catalogo)
        agregar_fila(RUTA_CONSULTAS, CAMPOS_CONSULTAS, fila)
        print(f"  {consulta['id']} ({escenario}) -> {fila['resultado'].upper()}")
    finally:
        cliente.close()



def _ok_key_invalida(resultado: dict) -> bool:
    texto = normalizar(resultado.get("respuesta"))
    return (resultado.get("http_status") == 200 and bool(texto)
            and "problema" not in texto and "error" not in texto)


def _ok_429(resultado: dict) -> bool:
    return resultado.get("http_status") == 200 and bool(resultado.get("respuesta"))


def _ok_tavily(resultado: dict) -> bool:
    return (resultado.get("http_status") == 200
            and "omega" in normalizar(resultado.get("respuesta")))


def _ok_turso(resultado: dict) -> bool:
    texto = resultado.get("respuesta") or ""
    return (resultado.get("http_status") == 200 and bool(texto.strip())
            and "<html" not in texto.lower() and "traceback" not in texto.lower())


def _rotaciones(ruta_log: Path) -> int:
    try:
        texto = ruta_log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0
    return texto.count("rotando a la siguiente key")


def ejecutar_escenario(nombre: str, puerto: int, env_extra: dict,
                       mensaje: str, validador, detalle_base: str,
                       solicitudes: int = SOLICITUDES,
                       consulta_resiliencia: dict | None = None,
                       catalogo: dict | None = None) -> list[dict]:
    ruta_log = DIR_RESULTADOS / f"servidor_{nombre}.log"
    if ruta_log.exists():
        ruta_log.unlink()
    proceso, archivo_log, base_url = lanzar_servidor(
        puerto, ruta_log, extra_env=env_extra)
    filas = []
    try:
        esperar_servidor(base_url, proceso, ruta_log)
        for indice in range(1, solicitudes + 1):
            cliente = httpx.Client(follow_redirects=True)
            try:
                if nombre == "key_invalida":
                    resultado = peticion_chat(cliente, base_url, mensaje)
                else:
                    peticion_chat(cliente, base_url, "Hola")
                    resultado = peticion_chat(cliente, base_url, mensaje)
            finally:
                cliente.close()
            ok = bool(validador(resultado))
            fila = {
                "escenario": nombre,
                "solicitud": indice,
                "http_status": resultado["http_status"],
                "ok": int(ok),
                "latencia_s": resultado["latencia_s"],
                "detalle": (f"{detalle_base}; respuesta="
                            f"{(resultado.get('respuesta') or '')[:140]!r}"),
            }
            filas.append(fila)
            agregar_fila(RUTA_TOLERANCIA, CAMPOS, fila)
            print(f"  {nombre} {indice}/{solicitudes}: "
                  f"{resultado['http_status']} {'OK' if ok else 'FALLO'} "
                  f"({resultado['latencia_s']}s)")
        if nombre == "key_invalida":
            rotaciones = _rotaciones(ruta_log)
            print(f"  {nombre}: rotaciones detectadas en log = {rotaciones}")
            for fila in filas:
                fila["detalle"] += f"; rotaciones={rotaciones}"
        if consulta_resiliencia is not None:
            _ejecutar_resiliencia(consulta_resiliencia, nombre, base_url,
                                  catalogo or {})
    finally:
        detener_servidor(proceso, archivo_log)
    # Reescribe las filas del escenario con el detalle final (rotaciones).
    todas = []
    if RUTA_TOLERANCIA.exists():
        import csv
        with open(RUTA_TOLERANCIA, "r", encoding="utf-8-sig", newline="") as archivo:
            todas = list(csv.DictReader(archivo))
    todas = [f for f in todas if f["escenario"] != nombre] + filas
    escribir_csv(RUTA_TOLERANCIA, CAMPOS, todas)
    return filas


def main() -> int:
    parser = argparse.ArgumentParser(description="Tolerancia a fallos SALUS")
    parser.add_argument("--solicitudes", type=int, default=SOLICITUDES)
    args = parser.parse_args()

    asegurar_dirs()
    escribir_csv(RUTA_TOLERANCIA, CAMPOS, [])
    todas = []
    solicitudes = args.solicitudes
    consultas = {c["id"]: c for c in cargar_consultas(RUTA_CONSULTAS_JSON)}
    catalogo = cargar_catalogo()
    _limpiar_resiliencia()

    # a) Primera key inválida: rotación con Groq real.
    real_keys = os.environ.get("GROQ_API_KEYS", "")
    env_a = {"GROQ_API_KEYS": "gsk_invalida," + real_keys}
    todas += ejecutar_escenario(
        "key_invalida", 8021, env_a, "Hola", _ok_key_invalida, "llm=real",
        solicitudes, consultas.get("A028"), catalogo)

    # b) 429 de Groq: mock local.
    mock_429, _, url_429 = iniciar_mock("429")
    try:
        env_b = {"GROQ_BASE_URL": url_429, "GROQ_API_KEYS": "gsk_mock"}
        todas += ejecutar_escenario(
            "429_groq", 8022, env_b, "¿Tienen omega 3?", _ok_429,
            "llm=mock_429", solicitudes, consultas.get("A029"), catalogo)
    finally:
        detener_mock(mock_429)

    # c) Tavily caído: LLM mock, Turso real.
    mock_ok, _, url_ok = iniciar_mock("ok")
    try:
        env_c = {"GROQ_BASE_URL": url_ok, "GROQ_API_KEYS": "gsk_mock",
                 "TAVILY_API_KEY": "tvly_invalida"}
        todas += ejecutar_escenario(
            "tavily_caido", 8023, env_c, "¿Cómo se toma el omega 3?", _ok_tavily,
            "llm=mock_ok; tavily=key_invalida; turso=real", solicitudes,
            consultas.get("A030"), catalogo)

        # d) Turso inaccesible: LLM mock, URL inválida.
        env_d = {"GROQ_BASE_URL": url_ok, "GROQ_API_KEYS": "gsk_mock",
                 "TURSO_URL": "https://turso-invalido.invalid",
                 "TURSO_TOKEN": "token-invalido"}
        todas += ejecutar_escenario(
            "turso_caido", 8024, env_d, "¿Tienen omega 3?", _ok_turso,
            "llm=mock_ok; turso=url_invalida", solicitudes)
    finally:
        detener_mock(mock_ok)

    resumen = []
    for escenario in ("key_invalida", "429_groq", "tavily_caido", "turso_caido"):
        filas = [f for f in todas if f["escenario"] == escenario]
        ok = sum(1 for f in filas if str(f["ok"]) == "1")
        porcentaje = round(ok / len(filas) * 100, 2) if filas else 0.0
        resumen.append({"escenario": escenario, "total": len(filas),
                        "ok": ok, "porcentaje": porcentaje})
    escribir_csv(RUTA_RESUMEN, CAMPOS_RESUMEN, resumen)
    print("\nTolerancia por escenario:")
    for fila in resumen:
        print(f"  {fila['escenario']}: {fila['ok']}/{fila['total']} "
              f"({fila['porcentaje']}%)")
    total = len(todas)
    ok_total = sum(1 for f in todas if str(f["ok"]) == "1")
    print(f"  GLOBAL: {ok_total}/{total} "
          f"({round(ok_total / total * 100, 2) if total else 0}%)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
