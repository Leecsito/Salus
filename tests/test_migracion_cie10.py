"""Migración idempotente de codigo_cie10 (sin tocar Turso real)."""
import asyncio
import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import migracion_cie10


class _Resultado:
    def __init__(self, rows):
        self.rows = rows


class _DB:
    """Simula el cliente libsql para PRAGMA/ALTER sin red."""

    def __init__(self, columnas):
        self.columnas = list(columnas)
        self.ejecutadas = []

    async def execute(self, sql, parametros=None):
        self.ejecutadas.append(sql)
        plano = sql.strip().upper()
        if plano.startswith("PRAGMA"):
            return _Resultado([
                (i, columna, "TEXT", 0, None, 0)
                for i, columna in enumerate(self.columnas)
            ])
        if plano.startswith("ALTER") and "CODIGO_CIE10" not in [
                c.upper() for c in self.columnas]:
            self.columnas.append("codigo_cie10")
        return _Resultado([])

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class MigracionCie10Test(unittest.TestCase):
    def _migrar(self, db):
        with patch.object(migracion_cie10, "URL", "https://test.turso.io"), \
             patch.object(migracion_cie10, "TOKEN", "token"), \
             patch.object(migracion_cie10.libsql_client, "create_client",
                          lambda **kwargs: db), \
             redirect_stdout(io.StringIO()):
            return asyncio.run(migracion_cie10.migrar())

    def test_agrega_la_columna_si_falta(self):
        db = _DB(["id", "nombre", "descripcion", "categoria_id"])
        self.assertTrue(self._migrar(db))
        self.assertTrue(any(
            "ALTER TABLE ENF_ENFERMEDADES ADD COLUMN CODIGO_CIE10 TEXT" in sql.upper()
            for sql in db.ejecutadas))
        self.assertIn("codigo_cie10", db.columnas)

    def test_es_idempotente(self):
        db = _DB(["id", "nombre", "descripcion", "categoria_id"])
        self.assertTrue(self._migrar(db))
        self.assertFalse(self._migrar(db))
        alter = [sql for sql in db.ejecutadas if sql.strip().upper().startswith("ALTER")]
        self.assertEqual(len(alter), 1)

    def test_no_hace_nada_si_ya_existe(self):
        db = _DB(["id", "nombre", "descripcion", "categoria_id", "codigo_cie10"])
        self.assertFalse(self._migrar(db))
        self.assertFalse(any(
            sql.strip().upper().startswith("ALTER") for sql in db.ejecutadas))


if __name__ == "__main__":
    unittest.main()
