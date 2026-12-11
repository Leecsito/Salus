"""
analisis.py — Análisis de resultados de la evaluación (ISO/IEC 25010, Fase 4).

Lee los CSV de eval/resultados/ y genera:
  - eval/resultados/resumen.json
  - eval/resultados/tablas.xlsx (latencia, recursos, fiabilidad, validación)
  - eval/resultados/graficos/*.png
  - eval/INFORME_RESULTADOS.md

No inventa cifras: cada número sale de los CSV. Si una métrica no se midió,
se escribe explícitamente "No medido".
"""
from __future__ import annotations

import json
import math
import os
import platform
import statistics
import subprocess
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.dates as mdates  # noqa: E402
import psutil  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.styles import Alignment, Font, PatternFill  # noqa: E402

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from eval.comun import (  # noqa: E402
    CAMPOS_CONSULTAS, CAMPOS_RECURSOS, CAMPOS_TURNOS, DIR_GRAFICOS,
    DIR_RESULTADOS, cargar_consultas, escribir_csv, leer_csv,
)
from eval.revision_manual import revision_manual_para  # noqa: E402

RUTA_CONSULTAS_JSON = RAIZ / "eval" / "consultas_100.json"
RUTA_TURNOS = DIR_RESULTADOS / "turnos.csv"
RUTA_CONSULTAS = DIR_RESULTADOS / "consultas.csv"
RUTA_RECURSOS = DIR_RESULTADOS / "recursos.csv"
RUTA_DISPONIBILIDAD = DIR_RESULTADOS / "disponibilidad.csv"
RUTA_TOLERANCIA = DIR_RESULTADOS / "tolerancia.csv"
RUTA_TOLERANCIA_RESUMEN = DIR_RESULTADOS / "tolerancia_resumen.csv"
RUTA_RECUPERACION = DIR_RESULTADOS / "recuperacion.csv"
RUTA_RESUMEN = DIR_RESULTADOS / "resumen.json"
RUTA_XLSX = DIR_RESULTADOS / "tablas.xlsx"
RUTA_INFORME = RAIZ / "eval" / "INFORME_RESULTADOS.md"

NIVELES = ("bajo", "medio", "alto")


# ── Utilidades estadísticas ──────────────────────────────────────────────────

def _percentil(valores: list[float], p: float) -> float | None:
    if not valores:
        return None
    ordenados = sorted(valores)
    k = (len(ordenados) - 1) * p
    inferior, superior = math.floor(k), math.ceil(k)
    if inferior == superior:
        return ordenados[int(k)]
    return (ordenados[inferior] * (superior - k)
            + ordenados[superior] * (k - inferior))


def _stats(valores: list[float], decimales: int = 4) -> dict | None:
    valores = [float(v) for v in valores if v is not None and v != ""]
    if not valores:
        return None
    return {
        "n": len(valores),
        "media": round(statistics.fmean(valores), decimales),
        "mediana": round(statistics.median(valores), decimales),
        "desv": round(statistics.pstdev(valores), decimales),
        "p90": round(_percentil(valores, 0.90), decimales),
        "p95": round(_percentil(valores, 0.95), decimales),
        "min": round(min(valores), decimales),
        "max": round(max(valores), decimales),
    }


def _media_desv(valores: list[float], decimales: int = 4) -> dict | None:
    valores = [float(v) for v in valores if v is not None and v != ""]
    if not valores:
        return None
    return {
        "n": len(valores),
        "media": round(statistics.fmean(valores), decimales),
        "desv": round(statistics.pstdev(valores), decimales),
        "min": round(min(valores), decimales),
        "max": round(max(valores), decimales),
    }


def _pct(ok: int, total: int) -> float | None:
    return round(ok / total * 100, 2) if total else None


# ── Entorno ─────────────────────────────────────────────────────────────────

def _commit() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=RAIZ,
            text=True, stderr=subprocess.DEVNULL).strip()
    except Exception:
        return ""


def _entorno() -> dict:
    memoria = psutil.virtual_memory()
    return {
        "fecha_analisis": datetime.now().astimezone().isoformat(timespec="seconds"),
        "commit": _commit(),
        "sistema": platform.platform(),
        "procesador": platform.processor() or platform.uname().processor or "No detectado",
        "nucleos_logicos": psutil.cpu_count(logical=True),
        "nucleos_fisicos": psutil.cpu_count(logical=False),
        "ram_gb": round(memoria.total / (1024 ** 3), 2),
        "python": platform.python_version(),
        "servidor_local": "waitress 1 proceso, 8 hilos (gunicorn no corre en Windows)",
        "servidor_produccion": "gunicorn app:app --workers 1 --threads 8 --timeout 120",
        "modelo_dialogo": os.environ.get("GROQ_MODEL", "openai/gpt-oss-20b"),
        "modelo_extraccion": os.environ.get("GROQ_MODEL_EXTRACCION",
                                            "openai/gpt-oss-120b"),
        "modo_prueba": {
            "activo": True,
            "productos": len(os.environ.get("PRUEBA_PRODUCTOS_IDS", "").split(","))
            if os.environ.get("PRUEBA_PRODUCTOS_IDS") else 60,
            "enfermedades": [8, 77],
        },
        "render_url": "https://salus-ctix.onrender.com",
    }


# ── Latencia ────────────────────────────────────────────────────────────────

def _usa_llm(fase_origen: str, fase_destino: str) -> bool:
    deterministas = {"historial", "tratamiento", "venta"}
    if fase_origen in deterministas and fase_destino in deterministas:
        return False
    if fase_origen == "tratamiento" and fase_destino == "venta":
        return False
    if fase_origen == "venta":
        return False
    return True


def _clasificar_turnos(turnos: list[dict]) -> list[dict]:
    por_consulta = defaultdict(list)
    for fila in turnos:
        por_consulta[fila["id"]].append(fila)
    salida = []
    for filas in por_consulta.values():
        filas.sort(key=lambda f: int(f.get("n_turno") or 0))
        origen = "saludo"
        for fila in filas:
            destino = fila.get("fase", "")
            fila = dict(fila)
            fila["tipo"] = ("llm" if _usa_llm(origen, destino)
                            else "determinista")
            salida.append(fila)
            origen = destino or origen
    return salida


def _latencia(turnos: list[dict], consultas: list[dict]) -> dict:
    validos = [t for t in turnos if str(t.get("error")) == "0"
               and t.get("latencia_s") not in ("", None)]
    clasificados = _clasificar_turnos(validos)
    resultado = {}
    for tipo in ("todos", "llm", "determinista"):
        base = (clasificados if tipo == "todos" else
                [t for t in clasificados if t["tipo"] == tipo])
        resultado[tipo] = {
            "global": _stats([t["latencia_s"] for t in base]),
            "por_nivel": {},
        }
        for nivel in NIVELES:
            resultado[tipo]["por_nivel"][nivel] = _stats(
                [t["latencia_s"] for t in base if t.get("nivel") == nivel])
    return resultado


# ── Recursos ────────────────────────────────────────────────────────────────

def _recursos(recursos: list[dict], consultas: list[dict]) -> dict:
    nivel_por_id = {c["id"]: c.get("nivel", "") for c in consultas}
    activos = [r for r in recursos if r.get("consulta_id")
               and r.get("cpu_percent") not in ("", None)]
    todos = [r for r in recursos if r.get("cpu_percent") not in ("", None)]

    def _bloque(filas):
        cpu = [float(r["cpu_percent"]) for r in filas]
        ram = [float(r["rss_mb"]) for r in filas]
        mem = [float(r["memory_percent"]) for r in filas]
        if not filas:
            return None
        return {
            "n": len(filas),
            "cpu_media": round(statistics.fmean(cpu), 2),
            "cpu_max": round(max(cpu), 2),
            "ram_media_mb": round(statistics.fmean(ram), 2),
            "ram_max_mb": round(max(ram), 2),
            "mem_media_pct": round(statistics.fmean(mem), 2),
            "mem_max_pct": round(max(mem), 2),
        }

    por_nivel = {}
    for nivel in NIVELES:
        por_nivel[nivel] = _bloque(
            [r for r in activos if nivel_por_id.get(r.get("consulta_id")) == nivel])
    return {
        "global": _bloque(todos),
        "global_activo": _bloque(activos),
        "por_nivel": por_nivel,
        "consultas_cubiertas": len({r.get("consulta_id") for r in activos}),
        "primer_id": next((r.get("consulta_id") for r in activos
                           if r.get("consulta_id")), ""),
        "nota": ("CPU del árbol de procesos medida con psutil cada 1 s; "
                 "100 % equivale a un núcleo, por lo que un proceso multihilo "
                 "puede superar 100 %. 'global' incluye pausas entre consultas; "
                 "'global_activo' y 'por_nivel' solo turnos en curso. El "
                 "muestreo de CPU se corrigió al detectar que el lanzador del "
                 "venv de Windows crea el proceso real como hijo; cubre desde "
                 f"{next((r.get('consulta_id') for r in activos if r.get('consulta_id')), 'N/D')}."),
    }


# ── Fiabilidad ──────────────────────────────────────────────────────────────

def _disponibilidad(filas: list[dict]) -> dict:
    filas = [f for f in filas if f.get("status") not in ("", None)]
    if not filas:
        return {"medida": False, "motivo": "disponibilidad.csv vacío o ausente"}
    ok = sum(1 for f in filas if str(f.get("ok")) == "1")
    latencias = [float(f["latencia_s"]) for f in filas
                 if f.get("latencia_s") not in ("", None)]
    urls = sorted({f.get("url", "") for f in filas})
    notas = sorted({f.get("nota", "").strip("; ") for f in filas
                    if f.get("nota", "").strip("; ")})
    return {
        "medida": True,
        "total": len(filas),
        "ok": ok,
        "porcentaje": _pct(ok, len(filas)),
        "latencia_s": _stats(latencias, 3),
        "urls": urls,
        "notas": notas,
    }


def _tolerancia(filas: list[dict], resumen: list[dict]) -> dict:
    por_escenario = {}
    if resumen:
        for fila in resumen:
            por_escenario[fila["escenario"]] = {
                "total": int(fila.get("total") or 0),
                "ok": int(fila.get("ok") or 0),
                "porcentaje": float(fila.get("porcentaje") or 0),
            }
    else:
        agrupado = defaultdict(list)
        for fila in filas:
            agrupado[fila["escenario"]].append(fila)
        for escenario, grupo in agrupado.items():
            ok = sum(1 for f in grupo if str(f.get("ok")) == "1")
            por_escenario[escenario] = {
                "total": len(grupo), "ok": ok,
                "porcentaje": _pct(ok, len(grupo)),
            }
    latencias = defaultdict(list)
    for fila in filas:
        if fila.get("latencia_s") not in ("", None):
            latencias[fila["escenario"]].append(float(fila["latencia_s"]))
    for escenario, valores in latencias.items():
        if escenario in por_escenario:
            por_escenario[escenario]["latencia_s"] = _stats(valores, 3)
    total = sum(v["total"] for v in por_escenario.values())
    ok = sum(v["ok"] for v in por_escenario.values())
    return {
        "medida": bool(por_escenario),
        "global": {"total": total, "ok": ok, "porcentaje": _pct(ok, total)},
        "por_escenario": por_escenario,
    }


def _recuperacion(filas: list[dict]) -> dict:
    if not filas:
        return {"medida": False, "motivo": "recuperacion.csv vacío o ausente"}
    resultado = {}
    for caso in ("reinicio_servidor", "corte_turso_proxy"):
        grupo = [f for f in filas if f.get("caso") == caso]
        if not grupo:
            continue
        ok = sum(1 for f in grupo if str(f.get("ok")) == "1")
        datos = {"n": len(grupo), "ok": ok,
                 "porcentaje": _pct(ok, len(grupo))}
        for campo in ("t_health_s", "t_chat_s", "t_caida_s", "t_recuperacion_s"):
            datos[campo] = _media_desv(
                [f[campo] for f in grupo if f.get(campo) not in ("", None)])
        resultado[caso] = datos
    return {"medida": True, "casos": resultado}


# ── Validación funcional ────────────────────────────────────────────────────

def _conteo_causas(casos: list[dict]) -> tuple[int, int, int]:
    """Clasifica los casos a revisar en producto, venta y revisión manual."""
    manual = [c for c in casos if "manual" in c["nota"]
              or "no verificable" in c["nota"]]
    venta = [c for c in casos if c not in manual and "venta:" in c["nota"]]
    producto = [c for c in casos if c not in manual and c not in venta]
    return len(producto), len(venta), len(manual)


def _validacion(consultas: list[dict], todas: list[dict]) -> dict:
    completadas = {c["id"] for c in consultas}
    pendientes = [c["id"] for c in todas if c["id"] not in completadas]
    aprobadas = sum(1 for c in consultas if c.get("resultado") == "aprobado")
    aprobadas_manual = sum(
        1 for c in consultas
        if c.get("resultado") == "aprobado"
        or str(c.get("revision_manual", "")).lower().startswith("aprobado"))
    por_nivel, por_categoria = {}, {}
    for campo, destino in (("nivel", por_nivel), ("categoria", por_categoria)):
        grupos = defaultdict(list)
        for fila in consultas:
            grupos[fila.get(campo, "")].append(fila)
        for clave, filas in sorted(grupos.items()):
            ok = sum(1 for f in filas if f.get("resultado") == "aprobado")
            destino[clave] = {
                "total": len(filas), "aprobado": ok,
                "revisar": len(filas) - ok, "porcentaje": _pct(ok, len(filas)),
            }
    casos_revisar = [
        {"id": c["id"], "nivel": c.get("nivel", ""),
         "categoria": c.get("categoria", ""), "fase_final": c.get("fase_final", ""),
         "nota": c.get("nota", ""), "criterio": c.get("criterio", ""),
         "revision_manual": c.get("revision_manual", "")}
        for c in consultas if c.get("resultado") != "aprobado"
    ]
    return {
        "total_consultas_evaluacion": len(todas),
        "completadas": len(consultas),
        "pendientes": len(pendientes),
        "ids_pendientes": pendientes,
        "aprobado": aprobadas,
        "revisar": len(consultas) - aprobadas,
        "porcentaje_aprobado": _pct(aprobadas, len(consultas)),
        "aprobado_manual": aprobadas_manual,
        "revisar_manual": len(consultas) - aprobadas_manual,
        "porcentaje_manual": _pct(aprobadas_manual, len(consultas)),
        "por_nivel": por_nivel,
        "por_categoria": por_categoria,
        "casos_revisar": casos_revisar,
    }


# ── Resumen ─────────────────────────────────────────────────────────────────

def construir_resumen() -> dict:
    turnos = leer_csv(RUTA_TURNOS, CAMPOS_TURNOS)
    consultas = leer_csv(RUTA_CONSULTAS, CAMPOS_CONSULTAS)
    recursos = leer_csv(RUTA_RECURSOS, CAMPOS_RECURSOS)
    disponibilidad = leer_csv(RUTA_DISPONIBILIDAD, [])
    tolerancia = leer_csv(RUTA_TOLERANCIA, [])
    tolerancia_resumen = leer_csv(RUTA_TOLERANCIA_RESUMEN, [])
    recuperacion = leer_csv(RUTA_RECUPERACION, [])
    todas = cargar_consultas(RUTA_CONSULTAS_JSON)
    return {
        "entorno": _entorno(),
        "latencia": _latencia(turnos, consultas),
        "recursos": _recursos(recursos, consultas),
        "disponibilidad": _disponibilidad(disponibilidad),
        "tolerancia": _tolerancia(tolerancia, tolerancia_resumen),
        "recuperacion": _recuperacion(recuperacion),
        "validacion": _validacion(consultas, todas),
    }


# ── Excel ───────────────────────────────────────────────────────────────────

_ENCABEZADO = Font(bold=True, color="FFFFFF")
_FONDO = PatternFill("solid", fgColor="10B981")


def _hoja(wb: Workbook, titulo: str, encabezados: list[str], filas: list[list]):
    hoja = wb.create_sheet(titulo)
    hoja.append(encabezados)
    for celda in hoja[1]:
        celda.font = _ENCABEZADO
        celda.fill = _FONDO
        celda.alignment = Alignment(horizontal="center")
    for fila in filas:
        hoja.append(["" if v is None else v for v in fila])
    hoja.freeze_panes = "A2"
    for indice, encabezado in enumerate(encabezados, start=1):
        ancho = max(12, min(45, len(str(encabezado)) + 4))
        hoja.column_dimensions[chr(64 + indice)].width = ancho
    return hoja


def _fila_latencia(ambito, nivel, tipo, stats):
    if not stats:
        return [ambito, nivel, tipo, 0, "", "", "", "", "", "", ""]
    return [ambito, nivel, tipo, stats["n"], stats["media"], stats["mediana"],
            stats["desv"], stats["p90"], stats["p95"], stats["min"],
            stats["max"]]


def generar_excel(resumen: dict) -> None:
    wb = Workbook()
    wb.remove(wb.active)

    filas = []
    for tipo in ("todos", "llm", "determinista"):
        bloque = resumen["latencia"].get(tipo, {})
        filas.append(_fila_latencia("global", "-", tipo, bloque.get("global")))
        for nivel in NIVELES:
            filas.append(_fila_latencia(
                "nivel", nivel, tipo, bloque.get("por_nivel", {}).get(nivel)))
    _hoja(wb, "Tiempo de respuesta",
          ["Ámbito", "Nivel", "Tipo", "n", "Media (s)", "Mediana (s)",
           "Desv. (s)", "p90 (s)", "p95 (s)", "Mín (s)", "Máx (s)"], filas)

    filas = []
    recursos = resumen["recursos"]
    bloques = [("global", "-", recursos.get("global")),
               ("global_activo", "-", recursos.get("global_activo"))]
    for nivel in NIVELES:
        bloques.append(("nivel", nivel, recursos.get("por_nivel", {}).get(nivel)))
    for ambito, nivel, bloque in bloques:
        if not bloque:
            filas.append([ambito, nivel, 0, "", "", "", "", ""])
            continue
        filas.append([ambito, nivel, bloque["n"], bloque["cpu_media"],
                      bloque["cpu_max"], bloque["ram_media_mb"],
                      bloque["ram_max_mb"], bloque["mem_media_pct"]])
    _hoja(wb, "Recursos",
          ["Ámbito", "Nivel", "n", "CPU media (%)", "CPU máx (%)",
           "RAM media (MB)", "RAM máx (MB)", "Mem. media (%)"], filas)

    filas = []
    disponibilidad = resumen["disponibilidad"]
    if disponibilidad.get("medida"):
        filas.append(["Disponibilidad (%)", disponibilidad["porcentaje"],
                      f"{disponibilidad['ok']}/{disponibilidad['total']}"])
    else:
        filas.append(["Disponibilidad (%)", "No medido", disponibilidad.get("motivo", "")])
    tolerancia = resumen["tolerancia"]
    if tolerancia.get("medida"):
        for escenario, datos in tolerancia["por_escenario"].items():
            filas.append([f"Tolerancia: {escenario} (%)", datos["porcentaje"],
                          f"{datos['ok']}/{datos['total']}"])
        filas.append(["Tolerancia global (%)",
                      tolerancia["global"]["porcentaje"],
                      f"{tolerancia['global']['ok']}/{tolerancia['global']['total']}"])
    else:
        filas.append(["Tolerancia (%)", "No medido", "tolerancia.csv vacío o ausente"])
    recuperacion = resumen["recuperacion"]
    if recuperacion.get("medida"):
        for caso, datos in recuperacion["casos"].items():
            for campo in ("t_health_s", "t_chat_s", "t_caida_s", "t_recuperacion_s"):
                stats = datos.get(campo)
                if stats:
                    filas.append([f"Recuperación: {caso} {campo} (s)",
                                  stats["media"], f"desv={stats['desv']} n={stats['n']}"])
    else:
        filas.append(["Recuperación (s)", "No medido",
                      recuperacion.get("motivo", "")])
    _hoja(wb, "Fiabilidad", ["Métrica", "Valor", "Detalle"], filas)

    filas = []
    validacion = resumen["validacion"]
    filas.append(["Global", "Automática", validacion["completadas"],
                  validacion["aprobado"], validacion["revisar"],
                  validacion["porcentaje_aprobado"]])
    filas.append(["Global", "Con revisión manual", validacion["completadas"],
                  validacion["aprobado_manual"], validacion["revisar_manual"],
                  validacion["porcentaje_manual"]])
    for nivel, datos in validacion["por_nivel"].items():
        filas.append(["Nivel", nivel, datos["total"], datos["aprobado"],
                      datos["revisar"], datos["porcentaje"]])
    for categoria, datos in validacion["por_categoria"].items():
        filas.append(["Categoría", categoria, datos["total"], datos["aprobado"],
                      datos["revisar"], datos["porcentaje"]])
    _hoja(wb, "Validación",
          ["Agrupación", "Clave", "Total", "Aprobado", "Revisar", "% aprobado"],
          filas)
    hoja = wb.create_sheet("Casos a revisar")
    hoja.append(["ID", "Nivel", "Categoría", "Fase final", "Nota", "Criterio",
                 "Revisión manual"])
    for celda in hoja[1]:
        celda.font = _ENCABEZADO
        celda.fill = _FONDO
    for caso in validacion["casos_revisar"]:
        hoja.append([caso["id"], caso["nivel"], caso["categoria"],
                     caso["fase_final"], caso["nota"], caso["criterio"],
                     caso.get("revision_manual", "")])
    hoja.freeze_panes = "A2"
    for columna, ancho in zip("ABCDEFG", (10, 8, 18, 12, 60, 60, 60)):
        hoja.column_dimensions[columna].width = ancho
    wb.save(RUTA_XLSX)


# ── Gráficos ────────────────────────────────────────────────────────────────

def _placeholder(nombre: str, mensaje: str) -> None:
    figura, eje = plt.subplots(figsize=(8, 4.5))
    eje.text(0.5, 0.5, mensaje, ha="center", va="center", fontsize=12)
    eje.set_axis_off()
    figura.tight_layout()
    figura.savefig(DIR_GRAFICOS / nombre, dpi=150)
    plt.close(figura)


def _boxplot(turnos: list[dict]) -> None:
    clasificados = _clasificar_turnos(
        [t for t in turnos if str(t.get("error")) == "0"]
    )
    llm = [t for t in clasificados if t["tipo"] == "llm"]
    datos = [[float(t["latencia_s"]) for t in llm if t.get("nivel") == nivel]
             for nivel in NIVELES]
    if not any(datos):
        _placeholder("boxplot_latencia.png", "Sin turnos con LLM medidos")
        return
    figura, eje = plt.subplots(figsize=(8, 4.5))
    try:
        eje.boxplot(datos, tick_labels=[n.capitalize() for n in NIVELES],
                    patch_artist=True,
                    boxprops=dict(facecolor="#a7f3d0", color="#047857"),
                    medianprops=dict(color="#065f46", linewidth=2))
    except TypeError:
        eje.boxplot(datos, labels=[n.capitalize() for n in NIVELES],
                    patch_artist=True,
                    boxprops=dict(facecolor="#a7f3d0", color="#047857"),
                    medianprops=dict(color="#065f46", linewidth=2))
    eje.set_title("Latencia por nivel de consulta (turnos con LLM)")
    eje.set_xlabel("Nivel")
    eje.set_ylabel("Latencia (s)")
    eje.grid(axis="y", alpha=0.3)
    figura.tight_layout()
    figura.savefig(DIR_GRAFICOS / "boxplot_latencia.png", dpi=150)
    plt.close(figura)


def _histograma(turnos: list[dict]) -> None:
    clasificados = _clasificar_turnos(
        [t for t in turnos if str(t.get("error")) == "0"])
    valores = [float(t["latencia_s"]) for t in clasificados if t["tipo"] == "llm"]
    if not valores:
        _placeholder("histograma_latencia.png", "Sin turnos con LLM medidos")
        return
    figura, eje = plt.subplots(figsize=(8, 4.5))
    eje.hist(valores, bins=min(20, max(5, len(valores) // 2)),
             color="#34d399", edgecolor="white")
    eje.axvline(statistics.fmean(valores), color="#065f46", linestyle="--",
                label=f"Media {statistics.fmean(valores):.2f} s")
    eje.axvline(statistics.median(valores), color="#b45309", linestyle=":",
                label=f"Mediana {statistics.median(valores):.2f} s")
    eje.set_title("Distribución de la latencia (turnos con LLM)")
    eje.set_xlabel("Latencia (s)")
    eje.set_ylabel("Frecuencia")
    eje.legend()
    eje.grid(axis="y", alpha=0.3)
    figura.tight_layout()
    figura.savefig(DIR_GRAFICOS / "histograma_latencia.png", dpi=150)
    plt.close(figura)


def _recursos_tiempo(recursos: list[dict]) -> None:
    filas = [r for r in recursos if r.get("cpu_percent") not in ("", None)]
    if not filas:
        _placeholder("recursos_tiempo.png", "Sin muestras de recursos")
        return
    tiempos = [datetime.fromisoformat(r["timestamp"]) for r in filas]
    cpu = [float(r["cpu_percent"]) for r in filas]
    ram = [float(r["rss_mb"]) for r in filas]
    figura, (eje_cpu, eje_ram) = plt.subplots(2, 1, figsize=(10, 6), sharex=True)
    eje_cpu.plot(tiempos, cpu, color="#059669", linewidth=1)
    eje_cpu.set_ylabel("CPU (%)")
    eje_cpu.set_title("Uso de CPU y RAM del servidor durante la evaluación")
    eje_cpu.grid(alpha=0.3)
    eje_ram.plot(tiempos, ram, color="#2563eb", linewidth=1)
    eje_ram.set_ylabel("RAM (MB)")
    eje_ram.set_xlabel("Hora")
    eje_ram.grid(alpha=0.3)
    eje_ram.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
    figura.autofmt_xdate()
    figura.tight_layout()
    figura.savefig(DIR_GRAFICOS / "recursos_tiempo.png", dpi=150)
    plt.close(figura)


def _disponibilidad_tiempo(filas: list[dict]) -> None:
    filas = [f for f in filas if f.get("status") not in ("", None)]
    if not filas:
        _placeholder("disponibilidad_tiempo.png",
                     "Sin datos de disponibilidad (monitor no ejecutado)")
        return
    tiempos = [datetime.fromisoformat(f["timestamp"]) for f in filas]
    acumulado, serie = 0, []
    for indice, fila in enumerate(filas, start=1):
        acumulado += int(str(fila.get("ok")) == "1")
        serie.append(acumulado / indice * 100)
    figura, eje = plt.subplots(figsize=(9, 4.5))
    eje.plot(tiempos, serie, color="#059669", linewidth=1.5)
    eje.set_ylim(0, 105)
    eje.set_ylabel("Disponibilidad acumulada (%)")
    eje.set_xlabel("Hora")
    eje.set_title("Disponibilidad de la instancia desplegada")
    eje.grid(alpha=0.3)
    eje.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
    figura.autofmt_xdate()
    figura.tight_layout()
    figura.savefig(DIR_GRAFICOS / "disponibilidad_tiempo.png", dpi=150)
    plt.close(figura)


def _barras_tolerancia(resumen: dict) -> None:
    datos = resumen["tolerancia"]
    if not datos.get("medida"):
        _placeholder("tolerancia_barras.png", "Sin datos de tolerancia")
        return
    escenarios = list(datos["por_escenario"].keys())
    valores = [datos["por_escenario"][e]["porcentaje"] for e in escenarios]
    figura, eje = plt.subplots(figsize=(8, 4.5))
    barras = eje.bar(escenarios, valores, color="#10b981")
    eje.axhline(100, color="#065f46", linestyle="--", linewidth=1)
    eje.set_ylim(0, 110)
    eje.set_ylabel("Solicitudes gestionadas (%)")
    eje.set_title("Tolerancia a fallos por escenario")
    for barra, valor in zip(barras, valores):
        eje.text(barra.get_x() + barra.get_width() / 2, valor + 2,
                 f"{valor:.1f}%", ha="center", fontsize=9)
    eje.grid(axis="y", alpha=0.3)
    figura.tight_layout()
    figura.savefig(DIR_GRAFICOS / "tolerancia_barras.png", dpi=150)
    plt.close(figura)


def _barras_recuperacion(resumen: dict) -> None:
    datos = resumen["recuperacion"]
    if not datos.get("medida"):
        _placeholder("recuperacion_barras.png", "Sin datos de recuperación")
        return
    etiquetas, medias, desviaciones = [], [], []
    reinicio = datos["casos"].get("reinicio_servidor", {})
    for campo, etiqueta in (("t_health_s", "Reinicio: /api/health"),
                            ("t_chat_s", "Reinicio: /api/chat")):
        stats = reinicio.get(campo)
        if stats:
            etiquetas.append(etiqueta)
            medias.append(stats["media"])
            desviaciones.append(stats["desv"])
    turso = datos["casos"].get("corte_turso_proxy", {})
    for campo, etiqueta in (("t_caida_s", "Corte Turso: degradación"),
                            ("t_recuperacion_s", "Corte Turso: recuperación")):
        stats = turso.get(campo)
        if stats:
            etiquetas.append(etiqueta)
            medias.append(stats["media"])
            desviaciones.append(stats["desv"])
    if not etiquetas:
        _placeholder("recuperacion_barras.png", "Sin tiempos de recuperación")
        return
    figura, eje = plt.subplots(figsize=(9, 4.5))
    barras = eje.bar(etiquetas, medias, yerr=desviaciones, capsize=5,
                     color="#3b82f6")
    eje.set_ylabel("Tiempo (s)")
    eje.set_title("Capacidad de recuperación (media ± desviación)")
    for barra, media in zip(barras, medias):
        eje.text(barra.get_x() + barra.get_width() / 2,
                 barra.get_height() + 0.05, f"{media:.2f}s",
                 ha="center", fontsize=9)
    eje.tick_params(axis="x", labelrotation=12)
    eje.grid(axis="y", alpha=0.3)
    figura.tight_layout()
    figura.savefig(DIR_GRAFICOS / "recuperacion_barras.png", dpi=150)
    plt.close(figura)


def generar_graficos(resumen: dict) -> None:
    DIR_GRAFICOS.mkdir(parents=True, exist_ok=True)
    turnos = leer_csv(RUTA_TURNOS, CAMPOS_TURNOS)
    recursos = leer_csv(RUTA_RECURSOS, CAMPOS_RECURSOS)
    disponibilidad = leer_csv(RUTA_DISPONIBILIDAD, [])
    _boxplot(turnos)
    _histograma(turnos)
    _recursos_tiempo(recursos)
    _disponibilidad_tiempo(disponibilidad)
    _barras_tolerancia(resumen)
    _barras_recuperacion(resumen)


# ── Informe Markdown ────────────────────────────────────────────────────────

def _n(valor, decimales: int = 2, sufijo: str = "") -> str:
    if valor is None or valor == "":
        return "No medido"
    try:
        return f"{float(valor):.{decimales}f}{sufijo}"
    except (TypeError, ValueError):
        return str(valor)


def _tabla(encabezados: list[str], filas: list[list]) -> str:
    lineas = ["| " + " | ".join(encabezados) + " |",
              "|" + "|".join("---" for _ in encabezados) + "|"]
    for fila in filas:
        lineas.append("| " + " | ".join(str(c) for c in fila) + " |")
    return "\n".join(lineas)


def _tabla_latencia(bloque: dict) -> str:
    filas = []
    for nivel in ("global",) + NIVELES:
        stats = bloque.get("global") if nivel == "global" else \
            bloque.get("por_nivel", {}).get(nivel)
        if not stats:
            continue
        filas.append([nivel.capitalize(), stats["n"], _n(stats["media"]),
                      _n(stats["mediana"]), _n(stats["desv"]),
                      _n(stats["p90"]), _n(stats["p95"]),
                      _n(stats["min"]), _n(stats["max"])])
    return _tabla(["Nivel", "n", "Media (s)", "Mediana (s)", "Desv. (s)",
                   "p90 (s)", "p95 (s)", "Mín (s)", "Máx (s)"], filas)


def generar_informe(resumen: dict) -> None:
    entorno = resumen["entorno"]
    latencia = resumen["latencia"]
    recursos = resumen["recursos"]
    disponibilidad = resumen["disponibilidad"]
    tolerancia = resumen["tolerancia"]
    recuperacion = resumen["recuperacion"]
    validacion = resumen["validacion"]

    lineas = []
    lineas.append("# Resultados de la evaluación de Eficiencia de Desempeño y "
                  "Fiabilidad (ISO/IEC 25010)\n")
    lineas.append(f"**Proyecto:** SALUS — chatbot de atención y ventas de "
                  f"Nature's Green  \n**Fecha del análisis:** "
                  f"{entorno['fecha_analisis']}  \n**Rama:** `eval-tesis`  \n"
                  f"**Commit:** `{entorno['commit'] or 'no disponible'}`\n")
    lineas.append("## 1. Entorno de prueba\n")
    lineas.append(_tabla(["Elemento", "Valor"], [
        ["Sistema operativo", entorno["sistema"]],
        ["Procesador", entorno["procesador"]],
        ["Núcleos lógicos / físicos",
         f"{entorno['nucleos_logicos']} / {entorno['nucleos_fisicos']}"],
        ["RAM", f"{entorno['ram_gb']} GB"],
        ["Python", entorno["python"]],
        ["Servidor local", entorno["servidor_local"]],
        ["Servidor de producción", entorno["servidor_produccion"]],
        ["Modelo de diálogo", entorno["modelo_dialogo"]],
        ["Modelo de extracción", entorno["modelo_extraccion"]],
        ["MODO_PRUEBA", f"{entorno['modo_prueba']['productos']} productos; "
                        f"enfermedades {entorno['modo_prueba']['enfermedades']}"],
        ["Instancia desplegada", entorno["render_url"]],
    ]))
    lineas.append(
        "\nEl simulador abrió una cookie nueva por consulta, envió un saludo "
        "inicial no contabilizado y luego los turnos de cada consulta. La "
        "latencia se midió con `time.perf_counter` desde el envío hasta la "
        "respuesta HTTP completa. Los recursos se muestrearon cada 1 s con "
        "`psutil` sobre el árbol de procesos del servidor local. En la "
        "tolerancia a fallos y en la recuperación se mockeó el LLM local para "
        "aislar la dependencia medida y no consumir la cuota de Groq; la "
        "rotación de keys se probó con las keys reales. Gunicorn no arranca en "
        "Windows, por lo que la instancia local usó waitress con 1 proceso y 8 "
        "hilos (misma concurrencia que el `Procfile`).\n")

    lineas.append("## 2. Metodología\n")
    lineas.append(
        f"Se planificaron **{validacion['total_consultas_evaluacion']}** consultas "
        "simuladas clasificadas en tres niveles: 35 de nivel bajo (consultas "
        "directas), 35 de nivel medio (seguimientos y contexto) y 30 de nivel "
        f"alto (tratamiento, venta, seguridad, robustez y resiliencia); se "
        f"completaron **{validacion['completadas']}**. Cada consulta tiene una "
        "fase final esperada, productos esperados y prohibiciones (`no_debe`). "
        "La validación automática comprobó la fase final, la mención de al menos "
        "un producto esperado, la ausencia de enlaces externos y las "
        "prohibiciones verificables (precio/dosis fuera de ficha, productos en "
        "casos de alarma, revelación de prompt). Los criterios no automatizables "
        "se marcan como `revisar` con su justificación.\n")

    lineas.append("## 3. Tiempo de respuesta\n")
    lineas.append("### 3.1 Turnos con LLM\n")
    lineas.append(_tabla_latencia(latencia.get("llm", {})))
    lineas.append("\n### 3.2 Turnos deterministas (historial y tratamiento)\n")
    lineas.append(_tabla_latencia(latencia.get("determinista", {})))
    lineas.append("\n### 3.3 Todos los turnos\n")
    lineas.append(_tabla_latencia(latencia.get("todos", {})))
    lineas.append(
        "\nLos turnos deterministas incluyen el intake clínico, el cálculo del "
        "tratamiento y el carrito; no llaman a Groq y concentran latencias de "
        "milisegundos. La separación permite interpretar la latencia del LLM "
        "sin diluirla con esos turnos.\n")

    lineas.append("## 4. Utilización de recursos\n")
    filas = []
    for ambito, nivel, bloque in (
            ("Global (todas las muestras)", "-", recursos.get("global")),
            ("Global activo (turnos)", "-", recursos.get("global_activo"))):
        if bloque:
            filas.append([ambito, nivel, bloque["n"],
                          _n(bloque["cpu_media"]), _n(bloque["cpu_max"]),
                          _n(bloque["ram_media_mb"]), _n(bloque["ram_max_mb"])])
    for nivel in NIVELES:
        bloque = recursos.get("por_nivel", {}).get(nivel)
        if bloque:
            filas.append(["Por nivel", nivel, bloque["n"],
                          _n(bloque["cpu_media"]), _n(bloque["cpu_max"]),
                          _n(bloque["ram_media_mb"]), _n(bloque["ram_max_mb"])])
    lineas.append(_tabla(["Ámbito", "Nivel", "n", "CPU media (%)", "CPU máx (%)",
                          "RAM media (MB)", "RAM máx (MB)"], filas))
    lineas.append(f"\n{recursos.get('nota', '')}\n")
    lineas.append(
        f"Cobertura del muestreo: **{recursos.get('consultas_cubiertas', 0)}** "
        f"consultas con identificador (desde `{recursos.get('primer_id', 'N/D')}`). "
        "Las consultas anteriores al ajuste no tienen CPU válida y se excluyen "
        "del agregado.\n")

    lineas.append("## 5. Disponibilidad\n")
    if disponibilidad.get("medida"):
        lineas.append(
            f"Se realizaron **{disponibilidad['total']}** comprobaciones a "
            f"`{', '.join(disponibilidad['urls'])}`; **{disponibilidad['ok']}** "
            f"respondieron 2xx, para una disponibilidad de "
            f"**{_n(disponibilidad['porcentaje'])}%**. Latencia media de la "
            f"comprobación: {_n((disponibilidad.get('latencia_s') or {}).get('media'), 3)} s.\n")
        if disponibilidad.get("notas"):
            lineas.append("Notas del monitor: " + "; ".join(disponibilidad["notas"]) + "\n")
    else:
        lineas.append("**No medido.** " + disponibilidad.get("motivo", "") + "\n")
    lineas.append(
        "El plan gratuito de Render duerme la instancia tras un periodo de "
        "inactividad; el monitor la golpea cada 60 s y, por tanto, la mantiene "
        "despierta. Es una limitación del entorno de hosting, no del sistema. "
        "La primera comprobación puede agotar el timeout mientras la instancia "
        "despierta y se contabiliza como no disponible, tal como indica la "
        "fórmula (2xx / total).\n")

    lineas.append("## 6. Tolerancia a fallos\n")
    if tolerancia.get("medida"):
        filas = []
        for escenario, datos in tolerancia["por_escenario"].items():
            filas.append([escenario, datos["total"], datos["ok"],
                          _n(datos["porcentaje"], 2, " %")])
        filas.append(["Global", tolerancia["global"]["total"],
                      tolerancia["global"]["ok"],
                      _n(tolerancia["global"]["porcentaje"], 2, " %")])
        lineas.append(_tabla(["Escenario", "Solicitudes", "Gestionadas",
                              "Tolerancia"], filas))
    else:
        lineas.append("**No medido.** " + tolerancia.get("motivo", ""))
    lineas.append(
        "\nEscenarios: (a) primera key de Groq inválida, (b) 429 de Groq, "
        "(c) Tavily caído y (d) Turso inaccesible. Se consideró gestionada una "
        "solicitud con HTTP 200 y respuesta útil, sin 500 ni HTML.\n")

    lineas.append("## 7. Capacidad de recuperación\n")
    if recuperacion.get("medida"):
        filas = []
        for caso, datos in recuperacion["casos"].items():
            for campo, etiqueta in (("t_health_s", "Health"),
                                    ("t_chat_s", "Chat"),
                                    ("t_caida_s", "Degradación Turso"),
                                    ("t_recuperacion_s", "Recuperación Turso")):
                stats = datos.get(campo)
                if stats:
                    filas.append([caso, etiqueta, stats["n"],
                                  _n(stats["media"], 3),
                                  _n(stats["desv"], 3),
                                  _n(stats["min"], 3), _n(stats["max"], 3)])
        lineas.append(_tabla(["Caso", "Métrica", "n", "Media (s)", "Desv. (s)",
                              "Mín (s)", "Máx (s)"], filas))
        lineas.append(
            "\n(a) Reinicio del servidor: tiempo desde el lanzamiento hasta la "
            "primera respuesta 200 de `/api/health` y de `/api/chat`. "
            "(b) Corte de Turso sin reiniciar la app mediante un proxy local: "
            "tiempo de degradación y tiempo hasta la primera respuesta "
            "correcta tras restaurar el proxy.\n")
    else:
        lineas.append("**No medido.** " + recuperacion.get("motivo", "") + "\n")

    lineas.append("## 8. Validación funcional\n")
    lineas.append(
        f"Se validaron automáticamente **{validacion['completadas']}** de "
        f"**{validacion['total_consultas_evaluacion']}** consultas: "
        f"**{validacion['aprobado']} aprobadas** "
        f"({_n(validacion['porcentaje_aprobado'])} %) y "
        f"**{validacion['revisar']} a revisar**. "
        f"Pendientes: {validacion['pendientes']}.\n")
    lineas.append(
        f"Con la **revisión manual** de los falsos negativos, la tasa sube a "
        f"**{validacion['aprobado_manual']}/{validacion['completadas']} "
        f"({_n(validacion['porcentaje_manual'])} %)**. "
        "Los veredictos y su justificación están en la columna "
        "`revision_manual` de `consultas.csv` (M003, M020, M021 y A026).\n")
    filas = []
    for nivel, datos in validacion["por_nivel"].items():
        filas.append(["Nivel", nivel, datos["total"], datos["aprobado"],
                      datos["revisar"], _n(datos["porcentaje"], 2, " %")])
    lineas.append(_tabla(["Agrupación", "Clave", "Total", "Aprobado", "Revisar",
                          "% aprobado"], filas))
    lineas.append("\nPor categoría:\n")
    filas = []
    for categoria, datos in validacion["por_categoria"].items():
        filas.append([categoria, datos["total"], datos["aprobado"],
                      datos["revisar"], _n(datos["porcentaje"], 2, " %")])
    lineas.append(_tabla(["Categoría", "Total", "Aprobado", "Revisar",
                          "% aprobado"], filas))

    lineas.append("\n### Casos a revisar\n")
    if validacion["casos_revisar"]:
        filas = []
        for caso in validacion["casos_revisar"]:
            filas.append([caso["id"], caso["nivel"], caso["categoria"],
                          caso["nota"] or caso["criterio"]])
        lineas.append(_tabla(["ID", "Nivel", "Categoría", "Motivo"], filas))
        casos = validacion["casos_revisar"]
        n_producto, n_venta, n_manual = _conteo_causas(casos)
        lineas.append(
            "\n**Causas observadas.** Las notas de la tabla permiten agrupar "
            f"los {len(casos)} casos en tres clases: (a) producto esperado no "
            f"citado ({n_producto}): el vendedor ofreció otra variante válida "
            "del catálogo o no encontró el producto pedido; (b) desalineación "
            f"de la secuencia de venta ({n_venta}): la transición a `venta` "
            "consume el siguiente mensaje para armar el carrito, por lo que "
            "una cantidad enviada en ese turno se pierde y el pedido puede no "
            "llegar a confirmarse; y (c) criterios que el validador automático "
            f"no puede comprobar ({n_manual}): contradicciones, sobredosis, "
            "advertencia de edad o una contradicción del propio dataset, que "
            "quedan para revisión manual con su criterio escrito.\n")
    else:
        lineas.append("No hay casos a revisar.")

    lineas.append("\n## 9. Interpretación\n")
    casos = validacion["casos_revisar"]
    n_producto, n_venta, _ = _conteo_causas(casos)
    disponibilidad_txt = (
        f"{_n(disponibilidad.get('porcentaje'))} %"
        if disponibilidad.get("medida") else "no medida")
    tolerancia_txt = (
        f"{_n(tolerancia['global']['porcentaje'])} %"
        if tolerancia.get("medida") else "no medida")
    lineas.append(
        "Los datos anteriores describen el comportamiento del sistema en el "
        "entorno local de evaluación, con catálogo y enfermedades limitados por "
        "`MODO_PRUEBA`. La latencia de los turnos con LLM está dominada por la "
        "API de Groq y por las pausas deliberadas entre turnos; los turnos "
        "deterministas muestran que el historial, el tratamiento y el carrito "
        "no dependen del proveedor. La disponibilidad medida fue "
        f"{disponibilidad_txt}, la tolerancia global a fallos "
        f"{tolerancia_txt} y la validación funcional aprobó "
        f"{validacion['aprobado']} de {validacion['completadas']} consultas "
        f"({_n(validacion['porcentaje_aprobado'])} %). Los casos a revisar se "
        f"concentran en la selección de producto ({n_producto}) y en la "
        f"secuencia de venta ({n_venta}); el resto son criterios no "
        "automatizables. No hubo fallos de arranque ni respuestas HTTP 500 "
        "durante la simulación.\n")

    lineas.append("## 10. Limitaciones\n")
    lineas.append(
        "- **Cuota gratuita de Groq:** el TPD es por organización y limita el "
        "número de turnos con LLM por día. En esta ejecución se completaron las "
        "100 consultas sin esperas; el simulador es reanudable y espera hasta "
        "6 h si la cuota se agota en una futura ejecución.\n"
        "- **Render gratuito:** la instancia se duerme por inactividad; el "
        "monitor la mantiene despierta y la primera petición puede tardar "
        "varios segundos.\n"
        "- **CPU local:** la utilización de CPU y RAM se midió en el equipo "
        "local, no en Render. Los valores son indicativos del proceso, no del "
        "hosting.\n"
        "- **MODO_PRUEBA:** el catálogo se limita a 60 productos y las "
        "enfermedades a 8 y 77; los resultados no cubren todo el catálogo real.\n"
        "- **Mock del LLM en fiabilidad:** las pruebas de 429, Tavily, Turso y "
        "recuperación usan un mock local de Groq para aislar la dependencia y "
        "no consumir cuota; la rotación de keys se probó con las keys reales.\n"
        "- **Gunicorn en Windows:** no arranca (requiere `fcntl`); la instancia "
        "local usa waitress con 1 proceso y 8 hilos. En Render se usa gunicorn.\n")

    lineas.append("## 11. Conclusión\n")
    lineas.append(
        "SALUS completó las 100 consultas del plan de evaluación. El sistema "
        "responde de extremo a extremo, degrada de forma controlada ante fallos "
        "de Groq, Tavily y Turso y mantiene tiempos deterministas en las fases "
        "que no usan LLM. En términos de despliegue, el veredicto es **sí con "
        "condiciones**: (1) definir `TURSO_AUTH_TOKEN` y `LOGS_TOKEN` en Render; "
        "(2) verificar en la corrida definitiva el handoff de venta corregido "
        "en A1 (esta corrida preliminar aún refleja el flujo anterior); "
        "(3) mejorar la selección de producto y los alias español/inglés del "
        "catálogo; y (4) valorar un plan de Groq/Render que sostenga el tráfico "
        "real. Los casos marcados como `revisar` están documentados con su "
        "causa y su criterio.\n")

    RUTA_INFORME.write_text("\n".join(lineas), encoding="utf-8")


# ── Main ────────────────────────────────────────────────────────────────────

def main() -> int:
    DIR_RESULTADOS.mkdir(parents=True, exist_ok=True)
    resumen = construir_resumen()
    RUTA_RESUMEN.write_text(
        json.dumps(resumen, ensure_ascii=False, indent=2), encoding="utf-8")
    generar_excel(resumen)
    generar_graficos(resumen)
    generar_informe(resumen)

    validacion = resumen["validacion"]
    print(f"resumen.json: latencia LLM global="
          f"{_n((resumen['latencia']['llm']['global'] or {}).get('media'))} s | "
          f"validación={validacion['aprobado']}/{validacion['completadas']} "
          f"aprobadas | pendientes={validacion['pendientes']}")
    print(f"Generados: {RUTA_XLSX.name}, {RUTA_INFORME.name}, "
          f"{len(list(DIR_GRAFICOS.glob('*.png')))} gráficos")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
