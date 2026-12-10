"""
muestrear_ahora.py — Muestreador de recursos para una ejecución en curso.

Se usa cuando el simulador ya está corriendo y se necesita corregir/reiniciar
el muestreo de CPU/RAM sin detener las consultas. Escribe (por defecto)
eval/resultados/recursos.csv desde el momento en que arranca; el `consulta_id`
se deduce de la última línea "[n/N] ID" del log del simulador.

Uso:
    python eval/muestrear_ahora.py --pid <pid_waitress> --horas 2
"""
from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from eval.comun import DIR_RESULTADOS  # noqa: E402
from eval.simulador import MuestreadorRecursos  # noqa: E402


class EstadoLog:
    """Lee la consulta en curso del log del simulador."""

    _PATRON = re.compile(r"^\[\d+/\d+\]\s+([A-Z]\d+)", re.MULTILINE)

    def __init__(self, ruta: Path):
        self.ruta = ruta

    def get(self) -> str:
        try:
            datos = self.ruta.read_bytes()
        except OSError:
            return ""
        texto = ""
        if datos.startswith(b"\xff\xfe") or datos.startswith(b"\xfe\xff"):
            texto = datos.decode("utf-16", errors="replace")
        else:
            texto = datos.decode("utf-8", errors="replace")
        coincidencias = self._PATRON.findall(texto)
        return coincidencias[-1] if coincidencias else ""


def main() -> int:
    parser = argparse.ArgumentParser(description="Muestreador de recursos en curso")
    parser.add_argument("--pid", type=int, required=True,
                        help="PID del proceso waitress (o su launcher)")
    parser.add_argument("--salida", default=str(DIR_RESULTADOS / "recursos.csv"))
    parser.add_argument("--log", default=str(DIR_RESULTADOS / "simulacion_consola.log"))
    parser.add_argument("--intervalo", type=float, default=1.0)
    parser.add_argument("--horas", type=float, default=2.0)
    args = parser.parse_args()

    estado = EstadoLog(Path(args.log))
    muestreador = MuestreadorRecursos(
        args.pid, estado, intervalo=args.intervalo,
        ruta=Path(args.salida), truncar=True)
    muestreador.start()
    limite = time.time() + args.horas * 3600
    try:
        while muestreador.is_alive() and time.time() < limite:
            time.sleep(1)
            if not estado.ruta.exists():
                continue
            try:
                # Si el proceso desaparece, el hilo termina solo.
                if not muestreador.is_alive():
                    break
            except Exception:
                break
    except KeyboardInterrupt:
        pass
    finally:
        muestreador.detener()
        muestreador.join(timeout=5)
    print(f"Muestreo terminado: {args.salida}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
