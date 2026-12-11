"""
simulador.py — Simulador de las 100 consultas de la evaluación (Fase 2).

Uso:
    python eval/simulador.py                     # ejecuta todas (reanudable)
    python eval/simulador.py --solo B001,M001    # solo algunas
    python eval/simulador.py --sin-pausa --limite 3
    python eval/simulador.py --forzar --solo A014

- Una sesión (cookie) nueva por consulta; se envía "Hola" (saludo) sin contarlo.
- Latencia por turno con time.perf_counter.
- Muestreo de CPU/RAM con psutil cada 1 s en un hilo aparte.
- Espera EVAL_PAUSA_S entre turnos que usan LLM.
- Ante cuota agotada: espera y reintenta cada 10 min (hasta 6 h).
- Reanudable: al reiniciar salta las consultas completas (turnos.csv).
- Las consultas de categoría `resiliencia` se ejecutan en `tolerancia.py`
  porque requieren instancias con fallos inyectados.
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
import threading
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import httpx
import psutil

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from eval.comun import (  # noqa: E402
    CAMPOS_CONSULTAS, CAMPOS_CUOTA, CAMPOS_RECURSOS, CAMPOS_TURNOS,
    DIR_RESULTADOS, HOST, MENSAJE_SIN_CUOTA, PUERTO_DEFECTO, RUTA_CONSULTAS,
    RUTA_CUOTA, RUTA_RECURSOS, RUTA_TURNOS, agregar_fila,
    agregar_respuesta_completa, asegurar_dirs, cargar_catalogo,
    cargar_consultas, cargar_respuestas_completas, detener_servidor,
    escribir_csv, esperar_servidor, lanzar_servidor, leer_csv, peticion_chat,
    puerto_disponible, validar_consulta,
)

RUTA_CONSULTAS_JSON = RAIZ / "eval" / "consultas_100.json"
FASES_DETERMINISTAS = {"historial", "tratamiento", "venta"}


class EstadoConsulta:
    """ID de la consulta en curso, compartido con el hilo de recursos."""

    def __init__(self):
        self._valor = ""
        self._candado = threading.Lock()

    def set(self, valor: str) -> None:
        with self._candado:
            self._valor = valor

    def get(self) -> str:
        with self._candado:
            return self._valor


class MuestreadorRecursos(threading.Thread):
    """Muestrea CPU/RAM del proceso del servidor y sus hijos cada `intervalo` s."""

    def __init__(self, pid: int, estado: EstadoConsulta, intervalo: float = 1.0,
                 ruta: Path | None = None, truncar: bool = False):
        super().__init__(daemon=True, name="muestreador-recursos")
        self.pid = pid
        self.estado = estado
        self.intervalo = intervalo
        self.ruta = Path(ruta) if ruta else RUTA_RECURSOS
        self.truncar = truncar
        self._detener = threading.Event()
        self._archivo = None
        self._ultimo_por_pid: dict[int, float] = {}
        self._ultimo_t = time.perf_counter()

    def detener(self) -> None:
        self._detener.set()

    def _cpu_total(self, proceso) -> float | None:
        try:
            tiempos = proceso.cpu_times()
            return float(tiempos.user + tiempos.system)
        except psutil.Error:
            return None

    def run(self) -> None:
        try:
            raiz = psutil.Process(self.pid)
        except psutil.Error:
            return
        self.ruta.parent.mkdir(parents=True, exist_ok=True)
        modo = "w" if self.truncar else "a"
        nuevo = self.truncar or not self.ruta.exists()
        self._archivo = open(self.ruta, modo, encoding="utf-8", newline="")
        escritor = csv.writer(self._archivo, lineterminator="\n")
        if nuevo:
            escritor.writerow(CAMPOS_RECURSOS)
            self._archivo.flush()
        try:
            # Línea base: el primer delta de CPU es 0.
            for proceso in [raiz] + raiz.children(recursive=True):
                total = self._cpu_total(proceso)
                if total is not None:
                    self._ultimo_por_pid[proceso.pid] = total
            self._ultimo_t = time.perf_counter()
            while not self._detener.wait(self.intervalo):
                ahora = time.perf_counter()
                try:
                    procesos = [raiz] + raiz.children(recursive=True)
                except psutil.Error:
                    procesos = [raiz]
                delta_cpu = 0.0
                rss = 0
                memoria = 0.0
                vivos = set()
                for proceso in procesos:
                    vivos.add(proceso.pid)
                    total = self._cpu_total(proceso)
                    if total is not None:
                        anterior = self._ultimo_por_pid.get(proceso.pid)
                        if anterior is not None:
                            delta_cpu += max(0.0, total - anterior)
                        self._ultimo_por_pid[proceso.pid] = total
                    try:
                        rss += proceso.memory_info().rss
                        memoria += proceso.memory_percent()
                    except psutil.Error:
                        continue
                # Descarta PIDs que ya no existen para no acumular basura.
                self._ultimo_por_pid = {
                    pid: valor for pid, valor in self._ultimo_por_pid.items()
                    if pid in vivos}
                intervalo_real = max(ahora - self._ultimo_t, 1e-6)
                cpu = delta_cpu / intervalo_real * 100
                self._ultimo_t = ahora
                escritor.writerow([
                    datetime.now().astimezone().isoformat(timespec="seconds"),
                    self.estado.get(),
                    round(cpu, 2),
                    round(rss / (1024 * 1024), 2),
                    round(memoria, 2),
                ])
                self._archivo.flush()
        finally:
            if self._archivo:
                self._archivo.close()


def _es_sin_cuota(resultado: dict) -> bool:
    texto = (resultado.get("respuesta") or "").lower()
    if MENSAJE_SIN_CUOTA.lower() in texto:
        return True
    if resultado.get("http_status") == 429 and "muy rápido" not in texto:
        return True
    return False


def _es_limite_por_minuto(resultado: dict) -> bool:
    texto = (resultado.get("respuesta") or "").lower()
    return resultado.get("http_status") == 429 and "muy rápido" in texto


def _usa_llm(fase_origen: str, fase_destino: str) -> bool:
    """True si el turno consumió cuota de Groq (estimación conservadora)."""
    if fase_origen in FASES_DETERMINISTAS and fase_destino in FASES_DETERMINISTAS:
        return False
    if fase_origen == "tratamiento" and fase_destino == "venta":
        return False
    if fase_origen == "venta":
        return False
    return True


def _enviar(cliente: httpx.Client, base_url: str, mensaje: str,
            consulta_id: str, n_turno: int, args) -> tuple[dict, bool]:
    """
    Envía un mensaje manejando cuota. Devuelve (resultado, abandonado).
    Si la cuota sigue agotada tras el máximo de espera, abandona la consulta.
    """
    limite = time.time() + args.max_espera_cuota
    while True:
        resultado = peticion_chat(cliente, base_url, mensaje, args.timeout)
        if _es_limite_por_minuto(resultado):
            time.sleep(60)
            continue
        if _es_sin_cuota(resultado):
            if time.time() >= limite:
                return resultado, True
            espera = args.reintento_cuota
            agregar_fila(RUTA_CUOTA, CAMPOS_CUOTA, {
                "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
                "consulta_id": consulta_id,
                "n_turno": n_turno,
                "motivo": "sin_cuota",
                "espera_s": espera,
                "accion": "espera y reintento",
            })
            print(f"  [cuota] {consulta_id} turno {n_turno}: sin cuota; "
                  f"esperando {espera}s")
            time.sleep(espera)
            continue
        return resultado, False


def _leer_estado(consultas: list[dict], forzar: bool) -> tuple[set[str], list[dict]]:
    """Carga el estado, limpia consultas incompletas y devuelve (completas, filas)."""
    filas = leer_csv(RUTA_TURNOS, CAMPOS_TURNOS)
    resultados = leer_csv(RUTA_CONSULTAS, CAMPOS_CONSULTAS)
    ids_actuales = {c["id"] for c in consultas}

    if forzar:
        filas = [f for f in filas if f["id"] not in ids_actuales]
        resultados = [f for f in resultados if f["id"] not in ids_actuales]

    por_id = defaultdict(list)
    for fila in filas:
        por_id[fila["id"]].append(fila)

    completas = set()
    for consulta in consultas:
        turnos = [f for f in por_id.get(consulta["id"], [])
                  if f.get("n_turno") not in ("", "0")]
        if (len(turnos) == len(consulta["turnos"])
                and all(f.get("error") == "0" for f in turnos)):
            completas.add(consulta["id"])

    incompletas = ids_actuales - completas
    filas = [f for f in filas if f["id"] not in incompletas]
    resultados = [f for f in resultados if f["id"] not in incompletas]
    escribir_csv(RUTA_TURNOS, CAMPOS_TURNOS, filas)
    escribir_csv(RUTA_CONSULTAS, CAMPOS_CONSULTAS, resultados)

    # Si una consulta estaba completa pero faltó su fila de validación, se agrega.
    ids_con_resultado = {f["id"] for f in resultados}
    por_id = defaultdict(list)
    for fila in filas:
        por_id[fila["id"]].append(fila)
    catalogo = None
    for consulta in consultas:
        if consulta["id"] in completas and consulta["id"] not in ids_con_resultado:
            if catalogo is None:
                catalogo = cargar_catalogo()
            registros = sorted(por_id[consulta["id"]],
                               key=lambda f: int(f.get("n_turno") or 0))
            agregar_fila(RUTA_CONSULTAS, CAMPOS_CONSULTAS,
                         validar_consulta(consulta, registros, catalogo))
    return completas, filas


def ejecutar_consulta(consulta: dict, base_url: str, args, estado: EstadoConsulta,
                      catalogo: dict) -> bool:
    """Ejecuta una consulta completa. Devuelve True si terminó sin errores."""
    estado.set(consulta["id"])
    cliente = httpx.Client(follow_redirects=True)
    registros = []
    try:
        saludo, abandonado = _enviar(cliente, base_url, "Hola", consulta["id"], 0, args)
        if abandonado or saludo["http_status"] != 200 or saludo["error"]:
            print(f"  [error] {consulta['id']}: falló el saludo "
                  f"({saludo['http_status']} {saludo['error']})")
            return False
        fase_origen = saludo.get("fase") or "atencion"
        if args.pausa:
            time.sleep(args.pausa)

        for n_turno, mensaje in enumerate(consulta["turnos"], start=1):
            resultado, abandonado = _enviar(
                cliente, base_url, mensaje, consulta["id"], n_turno, args)
            registros.append(resultado)
            error = resultado["error"]
            tipo_error = error
            if abandonado:
                tipo_error = "sin_cuota"
            fila = {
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
                "error": 1 if (error or abandonado) else 0,
                "tipo_error": tipo_error,
            }
            agregar_fila(RUTA_TURNOS, CAMPOS_TURNOS, fila)
            agregar_respuesta_completa(
                consulta["id"], n_turno, resultado["respuesta"])
            print(f"  {consulta['id']} turno {n_turno}/{len(consulta['turnos'])} "
                  f"-> {resultado['fase'] or '-'} | {resultado['latencia_s']}s"
                  + (f" | ERROR {tipo_error}" if tipo_error else ""))
            if abandonado or error:
                return False

            fase_destino = resultado.get("fase") or fase_origen
            if args.pausa and _usa_llm(fase_origen, fase_destino):
                time.sleep(args.pausa)
            fase_origen = fase_destino

        validacion = validar_consulta(consulta, registros, catalogo)
        agregar_fila(RUTA_CONSULTAS, CAMPOS_CONSULTAS, validacion)
        print(f"  {consulta['id']} -> {validacion['resultado'].upper()} "
              f"(fase={validacion['fase_final']})")
        return True
    finally:
        cliente.close()
        estado.set("")


def _seleccionar(consultas: list[dict], args) -> list[dict]:
    seleccion = consultas
    if not args.incluir_resiliencia:
        seleccion = [c for c in seleccion if c.get("categoria") != "resiliencia"]
    if args.solo:
        ids = {parte.strip() for parte in args.solo.split(",") if parte.strip()}
        seleccion = [c for c in seleccion if c["id"] in ids]
    if args.limite:
        seleccion = seleccion[:args.limite]
    return seleccion


def _revalidar(consultas: list[dict], args) -> int:
    """Recalcula la validación funcional desde turnos.csv sin gastar cuota."""
    filas = leer_csv(RUTA_TURNOS, CAMPOS_TURNOS)
    por_id = defaultdict(list)
    for fila in filas:
        por_id[fila["id"]].append(fila)
    catalogo = cargar_catalogo()
    existentes = {f["id"]: f for f in leer_csv(RUTA_CONSULTAS, CAMPOS_CONSULTAS)}
    completas = cargar_respuestas_completas()
    resultados = []
    for consulta in consultas:
        # A029 se ejecutó bajo un 429 simulado y su validación es específica
        # (fallback sin 500); no se recalcula con las reglas normales.
        if consulta["id"] == "A029" and "A029" in existentes:
            resultados.append(existentes["A029"])
            continue
        registros = sorted(
            [dict(f) for f in por_id.get(consulta["id"], [])
             if f.get("n_turno") not in ("", "0")],
            key=lambda f: int(f.get("n_turno") or 0))
        if (len(registros) != len(consulta["turnos"])
                or any(f.get("error") != "0" for f in registros)):
            continue
        truncado_sin_completa = False
        for registro in registros:
            clave = (consulta["id"], int(registro.get("n_turno") or 0))
            if clave in completas:
                registro["respuesta"] = completas[clave]
            elif len(registro.get("respuesta", "")) >= 500:
                truncado_sin_completa = True
        anterior = existentes.get(consulta["id"])
        if truncado_sin_completa and anterior \
                and anterior.get("resultado") == "aprobado":
            # La respuesta antigua quedó recortada a 500 caracteres y no hay
            # copia completa: se conserva la validación previa (hecha en
            # memoria con la respuesta íntegra) para no degradarla.
            resultados.append(anterior)
            continue
        resultados.append(validar_consulta(consulta, registros, catalogo))
    escribir_csv(RUTA_CONSULTAS, CAMPOS_CONSULTAS, resultados)
    aprobadas = sum(1 for r in resultados if r["resultado"] == "aprobado")
    print(f"Revalidación: {len(resultados)} consultas completas | "
          f"aprobadas={aprobadas} | revisar={len(resultados) - aprobadas}")
    for resultado in resultados:
        if resultado["resultado"] != "aprobado":
            print(f"  {resultado['id']}: {resultado['nota']}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Simulador de consultas SALUS")
    parser.add_argument("--consultas", default=str(RUTA_CONSULTAS_JSON))
    parser.add_argument("--base-url", default=f"http://{HOST}:{PUERTO_DEFECTO}")
    parser.add_argument("--puerto", type=int, default=PUERTO_DEFECTO)
    parser.add_argument("--solo", default="")
    parser.add_argument("--limite", type=int, default=0)
    parser.add_argument("--sin-servidor", action="store_true")
    parser.add_argument("--sin-pausa", action="store_true")
    parser.add_argument("--pausa", type=float,
                        default=float(os.environ.get("EVAL_PAUSA_S", "15")))
    parser.add_argument("--timeout", type=float, default=130.0)
    parser.add_argument("--reintento-cuota", type=float,
                        default=float(os.environ.get("EVAL_REINTENTO_CUOTA", "600")))
    parser.add_argument("--max-espera-cuota", type=float,
                        default=float(os.environ.get("EVAL_MAX_ESPERA_CUOTA", "21600")))
    parser.add_argument("--forzar", action="store_true",
                        help="reejecuta las consultas seleccionadas aunque estén completas")
    parser.add_argument("--incluir-resiliencia", action="store_true")
    parser.add_argument("--revalidar", action="store_true",
                        help="recalcula consultas.csv desde turnos.csv sin llamar a la API")
    args = parser.parse_args()

    if args.sin_pausa:
        args.pausa = 0.0

    asegurar_dirs()
    todas = cargar_consultas(Path(args.consultas))
    if args.revalidar:
        return _revalidar(todas, args)
    consultas = _seleccionar(todas, args)
    if not consultas:
        print("No hay consultas que ejecutar.")
        return 0

    completas, _ = _leer_estado(consultas, args.forzar)
    pendientes = [c for c in consultas if c["id"] not in completas]
    print(f"Consultas: {len(consultas)} | completas: {len(completas)} | "
          f"pendientes: {len(pendientes)}")
    if not pendientes:
        print("Nada pendiente. Usa --forzar para repetir.")
        return 0

    proceso = None
    archivo_log = None
    muestreador = None
    ruta_log = DIR_RESULTADOS / "servidor_local.log"
    try:
        if not args.sin_servidor:
            if not puerto_disponible(HOST, args.puerto):
                print(f"El puerto {args.puerto} está ocupado. "
                      f"Detén el proceso o usa --puerto.")
                return 2
            proceso, archivo_log, base_url = lanzar_servidor(
                args.puerto, ruta_log)
            args.base_url = base_url
            print(f"Servidor local: {base_url} (waitress, 1 proceso, 8 hilos)")
            esperar_servidor(base_url, proceso, ruta_log)

        estado = EstadoConsulta()
        if proceso is not None:
            muestreador = MuestreadorRecursos(proceso.pid, estado, intervalo=1.0)
            muestreador.start()

        catalogo = cargar_catalogo()
        print(f"Catálogo: {len(catalogo['nombres'])} productos, "
              f"{len(catalogo['precios'])} precios, "
              f"{len(catalogo['dosis'])} claves de dosis")

        exitos = 0
        for indice, consulta in enumerate(pendientes, start=1):
            print(f"[{indice}/{len(pendientes)}] {consulta['id']} "
                  f"({consulta.get('nivel')}/{consulta.get('categoria')})")
            if ejecutar_consulta(consulta, args.base_url, args, estado, catalogo):
                exitos += 1
        print(f"Terminado: {exitos}/{len(pendientes)} consultas sin error "
              f"en esta pasada.")
        return 0 if exitos == len(pendientes) else 1
    finally:
        if muestreador is not None:
            muestreador.detener()
            muestreador.join(timeout=5)
        detener_servidor(proceso, archivo_log)


if __name__ == "__main__":
    raise SystemExit(main())
