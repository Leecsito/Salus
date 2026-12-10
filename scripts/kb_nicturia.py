"""
kb_nicturia.py - Fase 4: agrega el síntoma nicturia a la enfermedad 77.

Uso:
    python scripts/kb_nicturia.py            # simulación
    python scripts/kb_nicturia.py --aplicar  # escribe

Solo hace INSERT en enf_sintomas, enf_sintoma_alias y enf_enfermedad_sintoma.
No modifica ni borra filas existentes. Guarda un respaldo JSON en Downloads y
escribe todo en una sola transacción.
"""
import argparse
import asyncio
import json
import os
import sys
from datetime import datetime
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(RAIZ / "scripts"))
os.chdir(RAIZ)

from dotenv import load_dotenv
import libsql_client

import kb_migracion as mig
from core.kb import normalizar

load_dotenv(RAIZ / ".env")

ENFERMEDAD_ID = 77
NOMBRE = "nicturia"
PESO = 1
ALIASES = [
    "nicturia",
    "orino mucho en la noche",
    "me levanto a orinar",
    "me levanto de noche a orinar",
    "voy mucho al baño en la noche",
    "tengo que orinar de noche",
    "despierto para orinar",
    "orina frecuente en la noche",
]


async def _leer(db, sql, parametros=None):
    resultado = await db.execute(sql, parametros or [])
    return [list(fila) for fila in resultado.rows]


def _backup_nicturia(sintomas, alias, enfsint):
    destino = (Path.home() / "Downloads" /
               f"respaldo_kb_fase4_nicturia_{datetime.now():%Y%m%d_%H%M%S}.json")
    destino.write_text(json.dumps({
        "enf_sintomas": sintomas,
        "enf_sintoma_alias": alias,
        "enf_enfermedad_sintoma": enfsint,
    }, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return destino


async def main():
    parser = argparse.ArgumentParser(description="Agrega nicturia a la enfermedad 77")
    parser.add_argument("--aplicar", action="store_true",
                        help="escribe en Turso (sin este flag solo simula)")
    args = parser.parse_args()

    url = os.environ.get("TURSO_URL")
    token_lectura = os.environ.get("TURSO_TOKEN")
    token_escritura = (os.environ.get("TURSO_AUTH_TOKEN")
                       or os.environ.get("TURSO_TOKEN_ESCRITURA"))
    if not url or not token_lectura:
        raise SystemExit("Faltan TURSO_URL/TURSO_TOKEN")
    if args.aplicar and not token_escritura:
        raise SystemExit("Falta TURSO_AUTH_TOKEN para --aplicar")

    async with libsql_client.create_client(
            url=url, auth_token=token_lectura) as db:
        sintomas = await _leer(db, "SELECT id, nombre, peso FROM enf_sintomas")
        alias = await _leer(db, "SELECT id, sintoma_id, alias FROM enf_sintoma_alias")
        enfsint = await _leer(
            db, "SELECT enfermedad_id, sintoma_id FROM enf_enfermedad_sintoma")
        enfermedad = await _leer(
            db, "SELECT id, nombre FROM enf_enfermedades WHERE id = ?",
            [ENFERMEDAD_ID])

    if not enfermedad:
        raise SystemExit(f"No existe la enfermedad {ENFERMEDAD_ID}")

    existente = next((s for s in sintomas if normalizar(s[1]) == normalizar(NOMBRE)), None)
    if existente:
        sintoma_id = int(existente[0])
        nuevo = False
    else:
        sintoma_id = max((int(s[0]) for s in sintomas), default=0) + 1
        nuevo = True

    alias_existentes = {
        normalizar(a[2]) for a in alias if int(a[1]) == sintoma_id
    }
    alias_faltantes = [a for a in ALIASES if normalizar(a) not in alias_existentes]
    vinculado = any(int(f[0]) == ENFERMEDAD_ID and int(f[1]) == sintoma_id
                    for f in enfsint)

    print(f"Base: {url}")
    print(f"Enfermedad: {enfermedad[0][0]} - {enfermedad[0][1]}")
    print(f"Síntoma: {NOMBRE} | id={sintoma_id} | "
          f"{'nuevo' if nuevo else 'ya existe'}")
    print(f"Alias a insertar: {len(alias_faltantes)} {alias_faltantes}")
    print(f"Vínculo con enfermedad {ENFERMEDAD_ID}: "
          f"{'ya existe' if vinculado else 'se insertará'}")

    if not args.aplicar:
        print("SIMULACIÓN: no se escribió nada. Usa --aplicar.")
        return

    sentencias = []
    if nuevo:
        sentencias.append({
            "sql": "INSERT OR IGNORE INTO enf_sintomas (id, nombre, peso) "
                   "VALUES (?,?,?)",
            "args": [sintoma_id, NOMBRE, PESO],
        })
    for texto in alias_faltantes:
        sentencias.append({
            "sql": "INSERT INTO enf_sintoma_alias (sintoma_id, alias) VALUES (?,?)",
            "args": [sintoma_id, texto],
        })
    if not vinculado:
        sentencias.append({
            "sql": "INSERT OR IGNORE INTO enf_enfermedad_sintoma "
                   "(enfermedad_id, sintoma_id) VALUES (?,?)",
            "args": [ENFERMEDAD_ID, sintoma_id],
        })

    respaldo = _backup_nicturia(sintomas, alias, enfsint)
    print(f"Respaldo previo: {respaldo}")
    await mig._transaccion(None, sentencias)
    print(f"Fase 4 aplicada: {len(sentencias)} sentencia(s) en una transacción.")

    async with libsql_client.create_client(
            url=url, auth_token=token_lectura) as db:
        verificado = await _leer(
            db, "SELECT id, nombre, peso FROM enf_sintomas WHERE id = ?",
            [sintoma_id])
        ver_alias = await _leer(
            db, "SELECT alias FROM enf_sintoma_alias WHERE sintoma_id = ? "
                "ORDER BY id", [sintoma_id])
        ver_vinculo = await _leer(
            db, "SELECT enfermedad_id, sintoma_id FROM enf_enfermedad_sintoma "
                "WHERE enfermedad_id = ? AND sintoma_id = ?",
            [ENFERMEDAD_ID, sintoma_id])
    print("Verificación:")
    print("  síntoma:", verificado)
    print("  alias:", [f[0] for f in ver_alias])
    print("  vínculo:", ver_vinculo)


if __name__ == "__main__":
    asyncio.run(main())
