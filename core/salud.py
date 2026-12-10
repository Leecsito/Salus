"""
salud.py — Comprobación de salud de SALUS (core).

`GET /api/health` responde sin tocar Groq. Con `?deep=1` se hace un
`SELECT 1` contra Turso para verificar también la base de datos.
"""
import asyncio

import libsql_client

from core.config import TURSO_URL, TURSO_TOKEN


async def ping_turso(timeout: float = 5.0) -> bool:
    """Devuelve True si Turso responde a un SELECT 1 dentro del timeout."""
    async with libsql_client.create_client(
            url=TURSO_URL, auth_token=TURSO_TOKEN) as db:
        resultado = await asyncio.wait_for(db.execute("SELECT 1"), timeout)
        return bool(resultado.rows)
