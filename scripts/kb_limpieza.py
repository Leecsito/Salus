"""
kb_limpieza.py - Limpieza de la KB (Fases 1-5 del encargo de limpieza).

Modo simulación:
    python scripts/kb_limpieza.py

Aplicar (con respaldo previo y transacción):
    python scripts/kb_limpieza.py --aplicar

Solo toca kb_condiciones, kb_condicion_alias y kb_producto_condicion.
No escribe en productos, enf_*, tratamientos ni tratamiento_productos.
"""
import argparse
import asyncio
import csv
import json
import os
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(RAIZ / "scripts"))
os.chdir(RAIZ)

from dotenv import load_dotenv
import libsql_client

import kb_migracion as mig

load_dotenv(RAIZ / ".env")
DESCARGAS = Path.home() / "Downloads"

TABLAS = ("kb_condiciones", "kb_condicion_alias", "kb_producto_condicion")
ESQUEMA_NUEVO = """CREATE TABLE IF NOT EXISTS kb_producto_condicion_nueva (
    producto_id INTEGER NOT NULL,
    condicion_id INTEGER NOT NULL,
    rol TEXT NOT NULL CHECK(rol IN ('principal','apoyo')),
    prioridad INTEGER NOT NULL DEFAULT 100,
    fuente TEXT NOT NULL CHECK(fuente IN ('negocio','ficha','fabricante','tratamiento_previo')),
    verificado INTEGER NOT NULL DEFAULT 0 CHECK(verificado IN (0,1)),
    nota TEXT,
    PRIMARY KEY(producto_id, condicion_id)
)"""
INDICES = [
    "CREATE INDEX IF NOT EXISTS idx_kb_producto_condicion ON kb_producto_condicion(condicion_id)",
    "CREATE INDEX IF NOT EXISTS idx_kb_condicion_producto ON kb_producto_condicion(producto_id)",
]


async def _leer(db, sql, args=None):
    r = await db.execute(sql, args or [])
    return [list(f) for f in r.rows]


async def _backup_tablas(db, nombre):
    datos = {}
    for tabla in TABLAS:
        datos[tabla] = await _leer(db, f"SELECT * FROM {tabla}")
    return mig._backup(nombre, datos)


def _insertar(sentencias, tabla, columnas, filas, tamano=100):
    for inicio in range(0, len(filas), tamano):
        grupo = filas[inicio:inicio + tamano]
        if not grupo:
            continue
        valores = ", ".join(
            "(" + ", ".join("?" for _ in columnas) + ")" for _ in grupo)
        args = [valor for fila in grupo for valor in fila]
        sentencias.append({
            "sql": f"INSERT INTO {tabla} ({', '.join(columnas)}) VALUES {valores}",
            "args": args,
        })


def _csv_revision(condiciones, relaciones, productos, visibles):
    destino = DESCARGAS / "kb_revision.csv"
    campos = ["producto_id", "producto", "condicion", "tipo", "rol", "fuente",
              "verificado", "frase", "revisar"]
    filas = []
    for relacion in relaciones.values():
        producto_id = int(relacion["producto_id"])
        condicion = condiciones[relacion["clave"]]
        revisar = ("SI" if relacion["fuente"] in ("ficha", "tratamiento_previo")
                   and visibles.get(producto_id, True) else "")
        filas.append({
            "producto_id": producto_id,
            "producto": productos.get(producto_id, {}).get("nombre", ""),
            "condicion": condicion["nombre"],
            "tipo": condicion["tipo"],
            "rol": relacion["rol"],
            "fuente": relacion["fuente"],
            "verificado": relacion["verificado"],
            "frase": relacion["nota"],
            "revisar": revisar,
        })
    filas.sort(key=lambda f: (f["producto"].lower(), f["condicion"].lower()))
    with open(destino, "w", newline="", encoding="utf-8-sig") as archivo:
        escritor = csv.DictWriter(archivo, fieldnames=campos)
        escritor.writeheader()
        escritor.writerows(filas)
    return destino


async def _recrear_check(db):
    info = await _leer(
        db, "SELECT sql FROM sqlite_master WHERE type='table' "
            "AND name='kb_producto_condicion'")
    if info and "tratamiento_previo" in (info[0][0] or ""):
        print("CHECK de kb_producto_condicion ya incluye tratamiento_previo")
        return
    print("Recreando kb_producto_condicion para ampliar el CHECK...")
    await mig._transaccion(db, [
        "DROP TABLE IF EXISTS kb_producto_condicion_nueva",
        ESQUEMA_NUEVO,
        "INSERT INTO kb_producto_condicion_nueva "
        "SELECT producto_id, condicion_id, rol, prioridad, fuente, verificado, nota "
        "FROM kb_producto_condicion",
    ])
    antes = (await _leer(db, "SELECT COUNT(*) FROM kb_producto_condicion"))[0][0]
    despues = (await _leer(
        db, "SELECT COUNT(*) FROM kb_producto_condicion_nueva"))[0][0]
    print("  filas antes/después:", antes, despues)
    if antes != despues:
        raise RuntimeError("La copia de kb_producto_condicion no coincide")
    await mig._transaccion(db, [
        "DROP TABLE kb_producto_condicion",
        "ALTER TABLE kb_producto_condicion_nueva RENAME TO kb_producto_condicion",
        *INDICES,
    ])
    print("  tabla recreada y verificada")


async def main():
    parser = argparse.ArgumentParser(description="Limpieza de la KB")
    parser.add_argument("--aplicar", action="store_true",
                        help="escribe en Turso (sin este flag solo simula)")
    args = parser.parse_args()

    url = os.environ["TURSO_URL"]
    token = os.environ["TURSO_TOKEN"]
    async with libsql_client.create_client(url=url, auth_token=token) as db:
        antes = {
            "fuente": await _leer(
                db, "SELECT fuente, COUNT(*) FROM kb_producto_condicion "
                    "GROUP BY fuente ORDER BY fuente"),
            "verificado": await _leer(
                db, "SELECT verificado, COUNT(*) FROM kb_producto_condicion "
                    "GROUP BY verificado ORDER BY verificado"),
            "rol": await _leer(
                db, "SELECT rol, COUNT(*) FROM kb_producto_condicion "
                    "GROUP BY rol ORDER BY rol"),
            "condiciones": (await _leer(db, "SELECT COUNT(*) FROM kb_condiciones"))[0][0],
            "alias": (await _leer(db, "SELECT COUNT(*) FROM kb_condicion_alias"))[0][0],
            "relaciones": (await _leer(db, "SELECT COUNT(*) FROM kb_producto_condicion"))[0][0],
        }
        fuentes = await mig._cargar_fuentes(db)
        condiciones, aliases, relaciones, productos = mig._construir(fuentes)
        visibles = {int(f[0]): not int(f[4] or 0) for f in fuentes["productos"]}
        despues = {
            "fuente": Counter(r["fuente"] for r in relaciones.values()),
            "verificado": Counter(r["verificado"] for r in relaciones.values()),
            "rol": Counter(r["rol"] for r in relaciones.values()),
            "condiciones": len(condiciones),
            "alias": sum(len(v) for v in aliases.values()),
            "relaciones": len(relaciones),
        }
        print("ANTES:", json.dumps(antes, ensure_ascii=False))
        print("DESPUÉS:", json.dumps(despues, ensure_ascii=False, default=dict))
        print("Fusiones:", mig._fusiones(fuentes))
        print("Frases excluidas:", len(mig.FRASES_RELLENO_EXCLUIDAS))

        if not args.aplicar:
            print("SIMULACIÓN: no se escribió nada.")
            return

        # 1) Respaldo antes de recrear el CHECK.
        respaldo = await _backup_tablas(db, "kb_limpieza_antes_check")
        print("Respaldo:", respaldo)
        await _recrear_check(db)

        # 2) IDs actuales por nombre_norm (se conservan los existentes).
        actuales = await _leer(db, "SELECT id, nombre_norm FROM kb_condiciones")
        ids = {fila[1]: int(fila[0]) for fila in actuales}
        siguiente = max(ids.values(), default=0) + 1
        for clave in condiciones:
            if clave not in ids:
                ids[clave] = siguiente
                siguiente += 1

        # 3) Reconstrucción completa en una transacción.
        respaldo = await _backup_tablas(db, "kb_limpieza_antes_datos")
        print("Respaldo:", respaldo)
        sentencias = [
            "DELETE FROM kb_producto_condicion",
            "DELETE FROM kb_condicion_alias",
            "DELETE FROM kb_condiciones",
        ]
        filas_cond = [[
            ids[clave], c["nombre"], c["nombre_norm"], c["tipo"], c["area"],
            c["cie10"], c["enfermedad_id"], c["sintoma_id"], 1,
        ] for clave, c in condiciones.items()]
        _insertar(sentencias, "kb_condiciones",
                  ["id", "nombre", "nombre_norm", "tipo", "area", "cie10",
                   "enfermedad_id", "sintoma_id", "activo"], filas_cond, 50)
        filas_alias = [[ids[clave], a["alias"], a["alias_norm"]]
                       for clave, lista in aliases.items()
                       for a in lista]
        _insertar(sentencias, "kb_condicion_alias",
                  ["condicion_id", "alias", "alias_norm"], filas_alias, 120)
        filas_rel = [[
            r["producto_id"], ids[r["clave"]], r["rol"], r["prioridad"],
            r["fuente"], r["verificado"], r["nota"],
        ] for r in relaciones.values()]
        _insertar(sentencias, "kb_producto_condicion",
                  ["producto_id", "condicion_id", "rol", "prioridad",
                   "fuente", "verificado", "nota"], filas_rel, 100)
        await mig._transaccion(db, sentencias)

        # 4) Verificación leyendo de nuevo.
        print("VERIFICACIÓN:")
        for tabla in TABLAS:
            total = (await _leer(db, f"SELECT COUNT(*) FROM {tabla}"))[0][0]
            print(" ", tabla, total)
        print(" ", await _leer(
            db, "SELECT fuente, verificado, rol, COUNT(*) "
                "FROM kb_producto_condicion GROUP BY fuente, verificado, rol "
                "ORDER BY fuente, verificado, rol"))
        print(" ", await _leer(
            db, "SELECT COUNT(*) FROM kb_condiciones c WHERE NOT EXISTS "
                "(SELECT 1 FROM kb_producto_condicion pc WHERE pc.condicion_id=c.id)"))

        csv_path = _csv_revision(condiciones, relaciones, productos, visibles)
        print("CSV revisión:", csv_path)


asyncio.run(main())
