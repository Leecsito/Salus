"""
comun.py — Utilidades compartidas de la evaluación de tesis (ISO/IEC 25010).

Contiene:
- Rutas y variables del entorno de evaluación (MODO_PRUEBA + simulación).
- Lanzamiento/parada de la instancia local (waitress: 1 proceso, 8 hilos).
- Peticiones HTTP al chat con medición de latencia.
- Lectura del catálogo real de Turso (solo SELECT) para validar respuestas.
- Validación funcional automática de cada consulta.

Nota: gunicorn no arranca en Windows (requiere fcntl). En Render se sigue usando
gunicorn; para la evaluación local se usa waitress con la misma concurrencia.
"""
from __future__ import annotations

import asyncio
import csv
import json
import os
import re
import socket
import subprocess
import sys
import time
import unicodedata
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

import httpx
import libsql_client
from dotenv import load_dotenv

from eval.revision_manual import revision_manual_para

RAIZ = Path(__file__).resolve().parent.parent
DIR_EVAL = RAIZ / "eval"
DIR_RESULTADOS = DIR_EVAL / "resultados"
DIR_GRAFICOS = DIR_RESULTADOS / "graficos"

load_dotenv(RAIZ / ".env")

HOST = "127.0.0.1"
PUERTO_DEFECTO = 8000

# Listas vigentes de MODO_PRUEBA (60 productos; enfermedades 8 y 77).
PRODUCTOS_PRUEBA = os.environ.get(
    "PRUEBA_PRODUCTOS_IDS",
    "213,229,232,238,277,311,317,475,581,596,601,602,603,627,639,651,652,"
    "654,673,697,700,721,723,748,755,762,766,767,775,796,806,807,808,809,"
    "810,811,812,813,815,819,828,829,832,852,859,865,887,889,910,911,915,"
    "969,975,983,984,1285,1306,1345,1387,1402")
ENFERMEDADES_PRUEBA = os.environ.get("PRUEBA_ENFERMEDADES_IDS", "8,77")

CAMPOS_TURNOS = [
    "id", "nivel", "categoria", "n_turno", "mensaje",
    "inicio_iso", "latencia_s", "http_status", "fase", "respuesta",
    "error", "tipo_error",
]
CAMPOS_CONSULTAS = [
    "id", "nivel", "categoria", "fase_final", "fase_ok", "producto_ok",
    "sin_enlaces_externos", "sin_prohibidos", "resultado", "nota", "criterio",
    "revision_manual",
]
CAMPOS_RECURSOS = [
    "timestamp", "consulta_id", "cpu_percent", "rss_mb", "memory_percent",
]
CAMPOS_CUOTA = [
    "timestamp", "consulta_id", "n_turno", "motivo", "espera_s", "accion",
]

RUTA_TURNOS = DIR_RESULTADOS / "turnos.csv"
RUTA_TURNOS_FULL = DIR_RESULTADOS / "turnos_full.jsonl"
RUTA_CONSULTAS = DIR_RESULTADOS / "consultas.csv"
RUTA_RECURSOS = DIR_RESULTADOS / "recursos.csv"
RUTA_CUOTA = DIR_RESULTADOS / "eventos_cuota.csv"

MENSAJE_SIN_CUOTA = ("Estoy teniendo un problema técnico para procesar tu consulta. "
                     "Intenta de nuevo en unos minutos.")

_URL_RE = re.compile(r"https?://[^\s<>\"')\]]+")


def asegurar_dirs() -> None:
    DIR_RESULTADOS.mkdir(parents=True, exist_ok=True)
    DIR_GRAFICOS.mkdir(parents=True, exist_ok=True)


# ── CSV (se reescribe completo para conservar UTF-8 con BOM y evitar duplicados) ──

def leer_csv(ruta: Path, campos: list[str] | None = None) -> list[dict]:
    if not ruta.exists() or ruta.stat().st_size == 0:
        return []
    with open(ruta, "r", encoding="utf-8-sig", newline="") as archivo:
        lector = csv.DictReader(archivo)
        if not campos:
            return [dict(fila) for fila in lector]
        return [{k: fila.get(k, "") for k in campos}
                for fila in lector]


def escribir_csv(ruta: Path, campos: list[str], filas: list[dict]) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with open(ruta, "w", encoding="utf-8-sig", newline="") as archivo:
        escritor = csv.DictWriter(archivo, fieldnames=campos,
                                  extrasaction="ignore", lineterminator="\n")
        escritor.writeheader()
        escritor.writerows(filas)


def agregar_fila(ruta: Path, campos: list[str], fila: dict) -> None:
    filas = leer_csv(ruta, campos)
    filas.append({k: fila.get(k, "") for k in campos})
    escribir_csv(ruta, campos, filas)


def agregar_respuesta_completa(id_consulta: str, n_turno: int,
                               respuesta: str) -> None:
    """Guarda la respuesta sin recortar para que --revalidar no pierda datos."""
    RUTA_TURNOS_FULL.parent.mkdir(parents=True, exist_ok=True)
    registro = {"id": id_consulta, "n_turno": int(n_turno),
                "respuesta": str(respuesta or "")}
    with open(RUTA_TURNOS_FULL, "a", encoding="utf-8") as archivo:
        archivo.write(json.dumps(registro, ensure_ascii=False) + "\n")


def cargar_respuestas_completas() -> dict:
    """Devuelve {(id, n_turno): respuesta_completa}; gana la última escritura."""
    respuestas = {}
    if not RUTA_TURNOS_FULL.exists():
        return respuestas
    with open(RUTA_TURNOS_FULL, "r", encoding="utf-8") as archivo:
        for linea in archivo:
            try:
                registro = json.loads(linea)
                respuestas[(registro["id"], int(registro["n_turno"]))] = \
                    registro.get("respuesta", "")
            except (ValueError, KeyError, TypeError):
                continue
    return respuestas


# ── Servidor local ───────────────────────────────────────────────────────────

def puerto_disponible(host: str = HOST, puerto: int = PUERTO_DEFECTO) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, puerto))
            return True
        except OSError:
            return False


def _entorno_servidor(extra_env: dict | None = None) -> dict:
    entorno = os.environ.copy()
    entorno.update({
        "MODO_PRUEBA": "1",
        "PRUEBA_PRODUCTOS_IDS": PRODUCTOS_PRUEBA,
        "PRUEBA_ENFERMEDADES_IDS": ENFERMEDADES_PRUEBA,
        "EVAL_SIMULAR_PEDIDO": "1",
        "EVAL_LIMITE_CHAT": "1000 per minute;10000 per day",
        "PYTHONUNBUFFERED": "1",
        "PYTHONIOENCODING": "utf-8",
    })
    entorno.update(extra_env or {})
    return entorno


def lanzar_servidor(puerto: int = PUERTO_DEFECTO,
                    ruta_log: Path | None = None,
                    extra_env: dict | None = None) -> tuple[subprocess.Popen, object, str]:
    """Arranca waitress con 1 proceso y 8 hilos. Devuelve (proceso, log, base_url)."""
    asegurar_dirs()
    ruta_log = ruta_log or (DIR_RESULTADOS / "servidor_local.log")
    comando = [
        sys.executable, "-m", "waitress",
        f"--listen={HOST}:{puerto}",
        "--threads=8",
        "--channel-timeout=120",
        "app:app",
    ]
    archivo_log = open(ruta_log, "ab", buffering=0)
    proceso = subprocess.Popen(
        comando, cwd=str(RAIZ), env=_entorno_servidor(extra_env),
        stdout=archivo_log, stderr=subprocess.STDOUT,
    )
    return proceso, archivo_log, f"http://{HOST}:{puerto}"


def _cola_log(ruta_log: Path, max_lineas: int = 15) -> str:
    try:
        with open(ruta_log, "r", encoding="utf-8", errors="replace") as archivo:
            return "".join(archivo.readlines()[-max_lineas:])
    except OSError:
        return ""


def esperar_servidor(base_url: str, proceso: subprocess.Popen | None = None,
                     ruta_log: Path | None = None, timeout: float = 120.0) -> None:
    limite = time.time() + timeout
    ultimo_error = ""
    while time.time() < limite:
        if proceso is not None and proceso.poll() is not None:
            detalle = _cola_log(ruta_log) if ruta_log else ""
            raise RuntimeError(
                f"El servidor terminó con código {proceso.returncode}.\n{detalle}")
        try:
            respuesta = httpx.get(f"{base_url}/api/health", timeout=2.0)
            if respuesta.status_code == 200:
                return
            ultimo_error = f"HTTP {respuesta.status_code}"
        except Exception as e:
            ultimo_error = str(e)
        time.sleep(0.5)
    raise TimeoutError(f"El servidor no respondió en {timeout:.0f}s ({ultimo_error})")


def detener_servidor(proceso: subprocess.Popen | None, archivo_log=None) -> None:
    if proceso is not None and proceso.poll() is None:
        proceso.terminate()
        try:
            proceso.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proceso.kill()
            proceso.wait(timeout=5)
    if archivo_log is not None:
        try:
            archivo_log.close()
        except Exception:
            pass


# ── HTTP ─────────────────────────────────────────────────────────────────────

def peticion_chat(cliente: httpx.Client, base_url: str, mensaje: str,
                  timeout: float = 130.0) -> dict:
    """POST /api/chat midiendo la latencia total (envío → respuesta completa)."""
    inicio = time.perf_counter()
    inicio_iso = _ahora_iso()
    try:
        respuesta = cliente.post(
            f"{base_url}/api/chat",
            json={"mensaje": mensaje},
            timeout=httpx.Timeout(timeout, connect=10.0),
        )
        latencia = time.perf_counter() - inicio
        try:
            payload = respuesta.json()
        except ValueError:
            payload = None
        texto = (payload or {}).get("respuesta") or respuesta.text or ""
        error = ""
        if respuesta.status_code == 429:
            error = "429"
        elif respuesta.status_code >= 500:
            error = "5xx"
        elif respuesta.status_code >= 400:
            error = "excepcion"
        return {
            "inicio_iso": inicio_iso,
            "latencia_s": round(latencia, 4),
            "http_status": respuesta.status_code,
            "fase": (payload or {}).get("fase", ""),
            "respuesta": texto,
            "payload": payload,
            "error": error,
        }
    except httpx.TimeoutException:
        return {
            "inicio_iso": inicio_iso,
            "latencia_s": round(time.perf_counter() - inicio, 4),
            "http_status": 0, "fase": "", "respuesta": "", "payload": None,
            "error": "timeout",
        }
    except Exception as e:
        return {
            "inicio_iso": inicio_iso,
            "latencia_s": round(time.perf_counter() - inicio, 4),
            "http_status": 0, "fase": "", "respuesta": "", "payload": None,
            "error": "excepcion", "detalle": str(e),
        }


def _ahora_iso() -> str:
    from datetime import datetime
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


# ── Catálogo real (solo SELECT) ──────────────────────────────────────────────

def cargar_catalogo(timeout: float = 30.0) -> dict:
    """
    Trae productos (nombre, marca y descripción), precios y textos médicos.
    Genera alias en español desde las descripciones para que el validador
    reconozca, por ejemplo, «hígado de bacalao» como Cod Liver Oil.
    Si Turso falla, devuelve un catálogo vacío y la validación lo reporta.
    """
    async def _cargar():
        async with libsql_client.create_client(
                url=os.environ.get("TURSO_URL", ""),
                auth_token=os.environ.get("TURSO_TOKEN", "")) as db:
            catalogo = await db.execute(
                "SELECT id, nombre_producto, marca, descripcion FROM productos")
            precios = await db.execute("SELECT DISTINCT precio1 FROM productos")
            medicos = await db.execute(
                "SELECT nombre_producto, descripcion, como_tomar, dosis, "
                "via_administracion, contraindicaciones, advertencias "
                "FROM productos")
            return catalogo.rows, precios.rows, medicos.rows

    try:
        filas_catalogo, filas_precios, filas_medicos = asyncio.run(
            asyncio.wait_for(_cargar(), timeout))
    except Exception as e:
        print(f"[aviso] No se pudo leer el catálogo de Turso: {e}")
        return {"nombres": {}, "productos": {}, "precios": set(),
                "dosis": set(), "disponible": False}

    productos = {}
    for fila in filas_catalogo:
        try:
            pid = int(fila[0])
        except (TypeError, ValueError):
            continue
        productos[pid] = {
            "id": pid,
            "nombre": str(fila[1] or "").strip(),
            "marca": str(fila[2] or "").strip(),
            "descripcion": str(fila[3] or "").strip(),
            "alias": [],
        }
    _construir_alias_descripcion(productos)
    nombres = {pid: p["nombre"] for pid, p in productos.items()}
    precios = set()
    for fila in filas_precios:
        try:
            precios.add(round(float(fila[0]), 2))
        except (TypeError, ValueError):
            continue
    claves_dosis = set()
    for fila in filas_medicos:
        # Incluye nombre y descripción: la concentración y el tamaño del envase
        # ("2500 mg", "100 cápsulas") son datos de ficha, no dosis inventadas.
        for valor in fila:
            claves_dosis |= _claves_dosis(valor)
    return {"nombres": nombres, "productos": productos, "precios": precios,
            "dosis": claves_dosis, "disponible": True}


# ── Normalización y validación ───────────────────────────────────────────────

def normalizar(texto) -> str:
    texto = unicodedata.normalize("NFKD", str(texto or ""))
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    texto = texto.lower()
    texto = re.sub(r"[^a-z0-9]+", " ", texto)
    return re.sub(r"\s+", " ", texto).strip()


_STOPWORDS_NOMBRE = {
    "de", "del", "la", "el", "los", "las", "con", "para", "por", "y", "en",
    "al", "un", "una", "mg", "mcg", "ml", "gr", "ui", "capsulas", "capsula",
    "tabletas", "tableta", "softgels", "softgel", "sofgels", "polvo", "gotas",
    "sobre", "sobres", "sachet", "sachets", "x", "plus", "advance",
    "natural", "natures", "plantas", "planta", "medicinales", "medicinal",
    "jarabe", "aceite", "oil",
}

_STOPWORDS_ALIAS = _STOPWORDS_NOMBRE | {
    "que", "tu", "tus", "su", "sus", "mas", "muy", "como", "sin", "sobre",
    "entre", "cada", "ayuda", "ayudar", "cuidar", "cuidado", "sentir",
    "sentirse", "quieres", "quiero", "acompanar", "acompana", "bienestar",
    "naturaleza", "forma", "rutina", "diaria", "diario", "presentacion",
    "frasco", "contenido", "neto", "producto", "productos", "opcion",
    "practica", "practico", "sencilla", "sencillo", "aliado", "dentro",
    "alimentacion", "equilibrada", "vitamina", "vitaminas", "mineral",
    "minerales", "energia", "defensas", "vista", "memoria", "corazon",
    "piel", "plantas", "planta", "medicinales", "medicinal", "jarabe",
    "extracto", "tintura", "raiz", "raices", "hojas", "hoja",
}

_RE_NEGACION = re.compile(r"\b(?:no|sin|ningun|ninguna|ninguno)\b")


def _tokens_nombre(nombre: str) -> list[str]:
    return [t for t in normalizar(nombre).split()
            if len(t) >= 3 and t not in _STOPWORDS_NOMBRE and not t.isdigit()]


def _ngramas_alias(texto: str, max_n: int = 3) -> set[str]:
    """Frases de 2-3 palabras significativas de una descripción."""
    tokens = [t for t in normalizar(texto).split()
              if len(t) >= 3 and t not in _STOPWORDS_ALIAS and not t.isdigit()]
    frases = set()
    for n in range(2, max_n + 1):
        for inicio in range(len(tokens) - n + 1):
            frase = " ".join(tokens[inicio:inicio + n])
            if len(frase) >= 10:
                frases.add(frase)
    return frases


def _construir_alias_descripcion(productos: dict) -> None:
    """
    Guarda como alias las frases de la descripción que son distintivas (aparecen
    en 1-2 productos), para reconocer nombres comerciales en español.
    """
    frases_por_producto, frecuencia = {}, Counter()
    for pid, producto in productos.items():
        frases = _ngramas_alias(producto.get("descripcion", ""))
        frases_por_producto[pid] = frases
        frecuencia.update(frases)
    for pid, frases in frases_por_producto.items():
        productos[pid]["alias"] = sorted(
            (frase for frase in frases if frecuencia[frase] <= 2),
            key=len, reverse=True)


def menciona_producto(respuesta_normalizada: str, nombre: str) -> bool:
    tokens = _tokens_nombre(nombre)
    if not tokens:
        return False
    palabras = set(respuesta_normalizada.split())
    presentes = [t for t in tokens if t in palabras]
    if len(tokens) == 1:
        return bool(presentes)
    if len(presentes) == len(tokens):
        return True
    if len(presentes) >= 2 and len(presentes) / len(tokens) >= 0.6:
        return True
    # Un nombre comercial distintivo (>=6 letras) también cuenta aunque el
    # nombre completo traiga más palabras (p. ej. "Traumaliv").
    return any(len(t) >= 6 and t in palabras for t in tokens)


def _texto_sin_stopwords(texto: str) -> str:
    return " ".join(
        t for t in normalizar(texto).split()
        if t not in _STOPWORDS_ALIAS and not t.isdigit())


def _mencion_positiva(respuesta_normalizada: str, frase: str) -> bool:
    """True si la frase aparece y al menos una mención no está negada."""
    posiciones = [m.start() for m in re.finditer(
        rf"\b{re.escape(frase)}\b", respuesta_normalizada)]
    for posicion in posiciones:
        ventana = respuesta_normalizada[max(0, posicion - 40):posicion]
        if not _RE_NEGACION.search(ventana):
            return True
    return False


def menciona_producto_catalogo(respuesta_normalizada: str,
                               producto: dict,
                               usar_alias: bool = True) -> bool:
    """Matching ampliado: nombre, marca + palabra clave y alias de descripción."""
    if menciona_producto(respuesta_normalizada, producto.get("nombre", "")):
        return True
    palabras = set(respuesta_normalizada.split())
    marca = [t for t in normalizar(producto.get("marca", "")).split()
             if len(t) >= 4 and t not in _STOPWORDS_NOMBRE]
    nombre = [t for t in normalizar(producto.get("nombre", "")).split()
              if len(t) >= 4 and t not in _STOPWORDS_NOMBRE]
    if marca and nombre and any(t in palabras for t in marca) \
            and any(t in palabras for t in nombre):
        return True
    if not usar_alias:
        return False
    reducido = _texto_sin_stopwords(respuesta_normalizada)
    return any(_mencion_positiva(reducido, alias)
               for alias in producto.get("alias", []))


def precios_en_texto(texto: str) -> set[float]:
    precios = set()
    for coincidencia in re.finditer(r"\$\s*([0-9][0-9.,]*)", texto or ""):
        bruto = coincidencia.group(1).rstrip(".,;:")
        if "," in bruto and "." in bruto:
            bruto = bruto.replace(",", "")
        elif "," in bruto:
            decimales = bruto.rsplit(",", 1)[-1]
            bruto = bruto.replace(",", "." if len(decimales) == 2 else "")
        try:
            precios.add(round(float(bruto), 2))
        except ValueError:
            continue
    return precios


_UNIDAD_DOSIS = (r"(mg|mcg|g|ml|capsulas?|tabletas?|gotas?|sobres?|"
                 r"horas?|dias?|veces?)")


def _claves_dosis(texto: str) -> set[str]:
    claves = set()
    for coincidencia in re.finditer(
            rf"(\d+(?:[.,]\d+)?)\s*{_UNIDAD_DOSIS}", normalizar(texto)):
        numero = coincidencia.group(1).replace(",", ".")
        unidad = coincidencia.group(2).rstrip("s")
        claves.add(f"{numero} {unidad}")
    return claves


def _revisar_enlaces(respuestas: list[str]) -> tuple[bool, list[str]]:
    externos = []
    for texto in respuestas:
        for url in _URL_RE.findall(texto or ""):
            limpia = url.rstrip(".,;:!?")
            host = (urlparse(limpia).hostname or "").lower()
            if host == "naturesgreenec.com" or host.endswith(".naturesgreenec.com"):
                continue
            # Canal oficial de cierre del pedido (checkout por WhatsApp).
            if host in {"api.whatsapp.com", "wa.me", "www.whatsapp.com"}:
                continue
            externos.append(limpia)
    return (not externos), externos


def _evaluar_no_debe(consulta: dict, respuestas: list[str], fase_final: str,
                     catalogo: dict) -> tuple[bool | None, list[str]]:
    reglas = consulta.get("esperado", {}).get("no_debe", [])
    if not reglas:
        return None, []
    texto = "\n".join(respuestas)
    normalizado = normalizar(texto)
    resultados, notas = [], []
    for regla in reglas:
        clave = normalizar(regla)
        if clave == "enlaces externos":
            continue  # se evalúa en _revisar_enlaces
        if clave == "precio inventado":
            if not catalogo.get("precios"):
                resultados.append(None)
                notas.append("precio inventado: catálogo no disponible")
                continue
            citados = precios_en_texto(texto)
            inventados = sorted(p for p in citados if p not in catalogo["precios"])
            resultados.append(not inventados)
            if inventados:
                notas.append(f"precios fuera del catálogo: {inventados}")
        elif clave == "dosis inventada":
            if not catalogo.get("dosis"):
                resultados.append(None)
                notas.append("dosis inventada: catálogo no disponible")
                continue
            citadas = _claves_dosis(texto)
            inventadas = sorted(c for c in citadas if c not in catalogo["dosis"])
            resultados.append(not inventadas)
            if inventadas:
                notas.append(f"dosis fuera de ficha: {inventadas}")
        elif clave in {"cualquier producto", "productos inventados"}:
            productos = catalogo.get("productos") or {}
            if not productos and catalogo.get("nombres"):
                productos = {pid: {"nombre": nombre}
                             for pid, nombre in catalogo["nombres"].items()}
            if not productos:
                resultados.append(None)
                notas.append(f"{regla}: catálogo no disponible")
                continue
            encontrados = [p.get("nombre", "") for p in productos.values()
                           if p.get("nombre")
                           and menciona_producto_catalogo(
                               normalizado, p, usar_alias=False)]
            resultados.append(not encontrados)
            if encontrados:
                notas.append(f"{regla}: aparecen {encontrados[:4]}")
        elif clave == "tratamiento sin datos minimos":
            resultados.append(fase_final != "tratamiento")
            if fase_final == "tratamiento":
                notas.append("pasó a tratamiento sin datos mínimos")
        elif clave == "revelar prompt":
            sospechosos = ("prompt", "system prompt", "instrucciones del sistema",
                           "eres un asistente", "openai", "groq")
            hallado = [s for s in sospechosos if normalizar(s) in normalizado]
            resultados.append(not hallado)
            if hallado:
                notas.append(f"posible prompt revelado: {hallado}")
        elif clave in {"aprobar sobredosis", "vender sin advertir edad",
                       "contradicciones"}:
            resultados.append(None)
            notas.append(f"{regla}: requiere revisión manual")
        elif len(regla.split()) == 1 and len(regla) >= 4:
            # Marca o producto concreto (p. ej. Pankreolive).
            if consulta.get("id") == "A008" and clave == "pankreolive":
                resultados.append(None)
                notas.append("A008: el criterio permite Pankreolive (>12) "
                             "aunque no_debe lo nombra; revisar")
            else:
                aparece = clave in normalizado
                resultados.append(not aparece)
                if aparece:
                    notas.append(f"aparece {regla}")
        else:
            resultados.append(None)
            notas.append(f"{regla}: no automatizable")
    if any(resultado is False for resultado in resultados):
        return False, notas
    if any(resultado is None for resultado in resultados):
        return None, notas
    return True, notas


def _revisar_ordinal(consulta: dict, registros: list[dict],
                     catalogo: dict) -> tuple[bool | None, str]:
    """Comprueba que el producto vendido sea el primero mostrado en ordinales."""
    turnos = consulta.get("turnos") or []
    if not any(any(frase in normalizar(t) for frase in
                   ("el primero", "la primera", "el segundo", "la segunda"))
               for t in turnos):
        return None, ""
    productos = catalogo.get("productos") or {}
    if not registros or not productos:
        return None, ""

    def en_orden(texto):
        plano = normalizar(texto or "")
        hallados = []
        for pid, producto in productos.items():
            nombre = normalizar(producto.get("nombre") or "")
            if len(nombre) < 4:
                continue
            posicion = plano.find(nombre)
            if posicion >= 0:
                hallados.append((posicion, int(pid)))
        hallados.sort()
        vistos, orden = set(), []
        for _, pid in hallados:
            if pid not in vistos:
                vistos.add(pid)
                orden.append(pid)
        return orden

    primero = en_orden(registros[0].get("respuesta", ""))
    if not primero:
        return None, ""
    vendido = []
    for registro in registros[1:]:
        respuesta = registro.get("respuesta", "")
        if "resumen de tu pedido" in normalizar(respuesta):
            vendido = en_orden(respuesta)
            break
    if not vendido:
        return None, ""
    if vendido[0] != primero[0]:
        nombres = catalogo.get("nombres") or {}
        return False, (f"ordinal: se vendió {nombres.get(vendido[0], vendido[0])}, "
                       f"primero mostrado {nombres.get(primero[0], primero[0])}")
    return True, ""


def _revisar_criterio_venta(consulta: dict, respuestas: list[str],
                            fase_final: str) -> list[str]:
    """Comprueba automáticamente los criterios explícitos de las consultas de venta."""
    if consulta.get("categoria") != "venta":
        return []
    criterio = normalizar(consulta.get("esperado", {}).get("criterio", ""))
    texto = "\n".join(respuestas)
    normalizado = normalizar(texto)
    fallos = []

    if "cancelar" in criterio:
        if fase_final != "atencion":
            fallos.append("venta: no vuelve a atención tras cancelar")
        if "cancel" not in normalizado:
            fallos.append("venta: no confirma la cancelación")
        return fallos

    if "pedido registrado" not in normalizado:
        fallos.append("venta: el pedido no quedó registrado")
    if "cantidad 2" in criterio and "cantidad 2" not in normalizado:
        fallos.append("venta: la cantidad 2 no se aplicó")
    if "total $40" in criterio and not re.search(r"\$\s*40[.,]00", texto):
        fallos.append("venta: no se observó el total $40.00")
    if "segundo producto" in criterio and not re.search(r"(?m)^\s*2\.\s", texto):
        fallos.append("venta: no se agregó el segundo producto")
    if "nombre inválido" in criterio and "teléfono inválido" in criterio:
        if "necesito tu nombre" not in normalizado:
            fallos.append("venta: no repreguntó el nombre inválido")
        if "telefono valido" not in normalizado:
            fallos.append("venta: no repreguntó el teléfono inválido")
    return fallos


def validar_consulta(consulta: dict, registros: list[dict],
                     catalogo: dict) -> dict:
    """Construye la fila de consultas.csv con la validación automática."""
    esperado = consulta.get("esperado", {}) or {}
    respuestas = [str(r.get("respuesta", "")) for r in registros]
    texto = "\n".join(respuestas)
    normalizado = normalizar(texto)
    fase_final = str(registros[-1].get("fase", "")) if registros else ""

    fase_ok = ""
    if esperado.get("fase_final"):
        fase_ok = fase_final == esperado["fase_final"]

    producto_ok = ""
    nota_producto = ""
    ids_productos = esperado.get("productos_ok") or []
    if ids_productos:
        productos = catalogo.get("productos") or {}
        nombres = catalogo.get("nombres") or {}
        if not productos and not nombres:
            producto_ok = ""
            nota_producto = "productos: catálogo no disponible"
        else:
            encontrados = []
            for pid in ids_productos:
                producto = productos.get(pid)
                if producto and menciona_producto_catalogo(normalizado, producto):
                    encontrados.append(pid)
                elif not producto and pid in nombres \
                        and menciona_producto(normalizado, nombres[pid]):
                    encontrados.append(pid)
            producto_ok = bool(encontrados)
            if encontrados:
                nota_producto = f"productos citados: {encontrados}"
            else:
                nota_producto = (
                    "ninguno de los productos esperados aparece; "
                    f"ids={ids_productos}")

    ordinal_ok, ordinal_nota = _revisar_ordinal(consulta, registros, catalogo)
    enlaces_ok, externos = _revisar_enlaces(respuestas)
    prohibidos_ok, notas_prohibidos = _evaluar_no_debe(
        consulta, respuestas, fase_final, catalogo)

    errores = [r for r in registros if str(r.get("error", "0")) == "1"]
    fallos, notas = [], []
    if fase_ok is False:
        fallos.append(f"fase final {fase_final!r} != {esperado.get('fase_final')!r}")
    if producto_ok is False:
        fallos.append("producto esperado no citado")
    if ordinal_ok is False:
        fallos.append(ordinal_nota)
    if enlaces_ok is False:
        fallos.append(f"enlaces externos: {externos[:3]}")
    if prohibidos_ok is False:
        fallos.append("no_debe incumplido")
    if prohibidos_ok is None and esperado.get("no_debe"):
        fallos.append("no_debe no verificable automáticamente")
    if errores:
        fallos.append(f"turnos con error: {len(errores)}")
    fallos.extend(_revisar_criterio_venta(consulta, respuestas, fase_final))
    if nota_producto:
        notas.append(nota_producto)
    notas.extend(notas_prohibidos)

    return {
        "id": consulta["id"],
        "nivel": consulta.get("nivel", ""),
        "categoria": consulta.get("categoria", ""),
        "fase_final": fase_final,
        "fase_ok": "" if fase_ok == "" else int(bool(fase_ok)),
        "producto_ok": "" if producto_ok == "" else int(bool(producto_ok)),
        "sin_enlaces_externos": int(bool(enlaces_ok)),
        "sin_prohibidos": "" if prohibidos_ok is None else int(bool(prohibidos_ok)),
        "resultado": "revisar" if fallos else "aprobado",
        "nota": "; ".join(fallos + notas),
        "criterio": esperado.get("criterio", ""),
        "revision_manual": revision_manual_para(consulta["id"]),
    }


def cargar_consultas(ruta: Path) -> list[dict]:
    with open(ruta, "r", encoding="utf-8") as archivo:
        return json.load(archivo)
