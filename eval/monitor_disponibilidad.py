"""
monitor_disponibilidad.py — Disponibilidad de la instancia desplegada (Fase 3.1).

Llama a GET /api/health cada 60 s (máximo 8 h). Si el endpoint todavía no está
desplegado en Render (404/405), cae a GET / y lo anota. Guarda
eval/resultados/disponibilidad.csv con marca de tiempo, status y latencia.

Disponibilidad = respuestas 2xx / total × 100.

Nota: el plan gratuito de Render duerme la instancia; este monitor, al golpearla
cada minuto, la mantiene despierta (limitación del entorno, no del sistema).
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from eval.comun import DIR_RESULTADOS, agregar_fila, asegurar_dirs  # noqa: E402

RUTA = DIR_RESULTADOS / "disponibilidad.csv"
CAMPOS = ["timestamp", "url", "status", "latencia_s", "ok", "nota"]


def main() -> int:
    parser = argparse.ArgumentParser(description="Monitor de disponibilidad")
    parser.add_argument("--base-url", default="https://salus-ctix.onrender.com")
    parser.add_argument("--endpoint", default="/api/health")
    parser.add_argument("--intervalo", type=float, default=60.0)
    parser.add_argument("--horas", type=float, default=8.0)
    parser.add_argument("--timeout", type=float, default=30.0)
    args = parser.parse_args()

    asegurar_dirs()
    endpoint = args.endpoint
    nota_fallback = ""
    limite = time.time() + args.horas * 3600
    total = ok = 0
    while time.time() < limite:
        inicio = time.perf_counter()
        url = args.base_url.rstrip("/") + endpoint
        try:
            respuesta = httpx.get(url, timeout=args.timeout, follow_redirects=True)
            latencia = round(time.perf_counter() - inicio, 3)
            status = respuesta.status_code
            if status in (404, 405) and endpoint == "/api/health":
                endpoint = "/"
                nota_fallback = "endpoint /api/health no desplegado; se usa /"
                print(f"[aviso] {nota_fallback}")
                continue
            correcta = 200 <= status < 300
            nota = nota_fallback
        except Exception as e:
            latencia = round(time.perf_counter() - inicio, 3)
            status = 0
            correcta = False
            nota = f"{nota_fallback}; error={type(e).__name__}: {e}"
        total += 1
        ok += int(correcta)
        agregar_fila(RUTA, CAMPOS, {
            "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
            "url": url,
            "status": status,
            "latencia_s": latencia,
            "ok": int(correcta),
            "nota": nota,
        })
        print(f"{datetime.now():%H:%M:%S} {status} {latencia}s "
              f"{'OK' if correcta else 'FALLO'} ({ok}/{total})")
        restante = args.intervalo - (time.perf_counter() - inicio)
        if restante > 0:
            time.sleep(restante)

    porcentaje = round(ok / total * 100, 2) if total else 0.0
    print(f"\nDisponibilidad: {ok}/{total} = {porcentaje}%")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
