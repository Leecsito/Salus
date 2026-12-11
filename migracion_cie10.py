"""
migracion_cie10.py — Migración idempotente de `enf_enfermedades`.

Agrega la columna `codigo_cie10 TEXT` (NULL permitido) a la tabla existente
`enf_enfermedades` en Turso. Es el ÚNICO cambio de esquema permitido del
proyecto y solo se ejecuta una vez: si la columna ya existe, no hace nada.

Uso:
    python migracion_cie10.py

Credenciales:
- URL: `TURSO_DATABASE_URL` o `TURSO_URL`.
- Token: `TURSO_AUTH_TOKEN` (token de escritura) o `TURSO_TOKEN`.
  El token del chatbot es de solo lectura; para migrar hay que usar uno con
  permiso de escritura (`turso db tokens create <base-de-datos>`).

El script no imprime credenciales ni datos de salud.
"""
import asyncio
import os
import sys

import libsql_client

from core.config import TURSO_TOKEN, TURSO_URL

# `libsql_client` funciona por HTTPS; el endpoint `libsql://` se traduce para
# evitar el fallo de handshake WebSocket en algunos entornos (Render/Windows).
URL = os.environ.get("TURSO_URL") or os.environ.get("TURSO_DATABASE_URL") or TURSO_URL
if URL.startswith("libsql://"):
    URL = "https://" + URL[len("libsql://"):]
TOKEN = os.environ.get("TURSO_AUTH_TOKEN") or TURSO_TOKEN

COLUMNA = "codigo_cie10"


async def _columna_existe(db) -> bool:
    resultado = await db.execute("PRAGMA table_info(enf_enfermedades)")
    return any(str(fila[1]) == COLUMNA for fila in resultado.rows)


async def migrar() -> bool:
    """Devuelve True si agregó la columna; False si ya existía."""
    if not URL or not TOKEN:
        raise EnvironmentError(
            "Faltan TURSO_URL/TURSO_DATABASE_URL o el token de Turso.")

    async with libsql_client.create_client(url=URL, auth_token=TOKEN) as db:
        if await _columna_existe(db):
            print(f"La columna {COLUMNA} ya existe en enf_enfermedades. Nada que hacer.")
            return False

        await db.execute(
            f"ALTER TABLE enf_enfermedades ADD COLUMN {COLUMNA} TEXT")
        if not await _columna_existe(db):
            raise RuntimeError(
                f"El ALTER se ejecutó pero {COLUMNA} no aparece en enf_enfermedades.")
        print(f"Columna {COLUMNA} agregada a enf_enfermedades.")
        return True


def main() -> int:
    try:
        asyncio.run(migrar())
    except Exception as e:
        print(f"ERROR: no se pudo ejecutar la migración: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
