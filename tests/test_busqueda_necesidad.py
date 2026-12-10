"""Búsqueda por necesidad con sinónimos y descripción en español."""
import asyncio
import sqlite3
import unittest
from unittest.mock import patch

from core.necesidades import expandir_necesidad
from producto import database


def _fila(nombre, marca, descripcion, para_que_sirve, stock=10):
    return (nombre, marca, descripcion, 10.0, "slug", para_que_sirve,
            None, None, None, None, None, None, None, stock)


class SinonimosTest(unittest.TestCase):
    def test_grupos_de_necesidad(self):
        self.assertIn("renal", expandir_necesidad("riñones"))
        self.assertIn("vias urinarias", expandir_necesidad("cálculos"))
        self.assertIn("ojos", expandir_necesidad("ojos cansados"))
        self.assertIn("glucosa", expandir_necesidad("azúcar"))
        self.assertIn("intestino", expandir_necesidad("estreñimiento"))
        self.assertIn("gripe", expandir_necesidad("defensas"))
        self.assertIn("hepatico", expandir_necesidad("hígado"))
        self.assertIn("edema", expandir_necesidad("retención de líquidos"))
        self.assertIn("gota", expandir_necesidad("ácido úrico"))


class BusquedaNecesidadSQLiteTest(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute("""
            CREATE TABLE productos (
                nombre_producto TEXT, marca TEXT, descripcion TEXT,
                precio1 REAL, slug TEXT, para_que_sirve TEXT,
                como_tomar TEXT, dosis TEXT, via_administracion TEXT,
                edad_recomendada TEXT, contraindicaciones TEXT,
                advertencias TEXT, recomendaciones TEXT, stock INTEGER
            )
        """)
        filas = [
            _fila("Cod Liver Oil 20 Max", "MDX",
                  "Aceite de hígado de bacalao para defensas y vista.",
                  "defensas y vista"),
            _fila("Vistamax 545mg", "American Natural",
                  "Vitamina C, zinc y ginkgo para cuidar tu vista.",
                  "salud visual"),
            _fila("Glucova 60 Tabletas", "Tulsi",
                  "Ayuda a mantener el azúcar bajo control.",
                  "glucosa y diabetes"),
            _fila("Digestyc 30 Sobres", "Essencial Green",
                  "Aloe y pitahaya para el estreñimiento y el intestino.",
                  "digestión e intestino"),
            _fila("Chanca Piedra 500mg", "Labmac",
                  "Planta tradicional para cuidar tus riñones y vías urinarias.",
                  "renal y vías urinarias"),
            _fila("Omega 3 2400mg", "Only Natural",
                  "Omega 3 para corazón, mente y vista.", "vista"),
            _fila("Prostageron 60 Cápsulas", "Farmacéutica",
                  "Ayuda en las molestias de la próstata y reduce la "
                  "retención de líquidos.", "próstata"),
            _fila("Antigas 40 Tabletas", "Farmacéutica",
                  "Alivia los gases, la hinchazón y la indigestión.",
                  "digestión"),
            _fila("A-Úrico 40 Tabletas", "Farmacéutica",
                  "Ayuda a controlar niveles elevados de ácido úrico y la gota.",
                  "ácido úrico"),
        ]
        self.conn.executemany(
            "INSERT INTO productos VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", filas)
        self.conn.commit()

        async def fake_consultar(sql, parametros):
            return [database._fila_a_dict(row)
                    for row in self.conn.execute(sql, parametros)]

        self.patch = patch.object(database, "_consultar", fake_consultar)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.conn.close()

    def _necesidad(self, texto):
        return [p["nombre"] for p in asyncio.run(
            database.buscar_por_necesidad(texto))]

    def test_encuentra_nombre_ingles_por_descripcion_espanola(self):
        nombres = [p["nombre"] for p in asyncio.run(
            database.buscar_producto("aceite de hígado de bacalao"))]
        self.assertIn("Cod Liver Oil 20 Max", nombres)

    def test_necesidades_expandidas(self):
        self.assertIn("Chanca Piedra 500mg", self._necesidad("riñones"))
        self.assertIn("Glucova 60 Tabletas", self._necesidad("azúcar"))
        self.assertIn("Digestyc 30 Sobres", self._necesidad("estreñimiento"))
        self.assertIn("Vistamax 545mg", self._necesidad("ojos cansados"))
        self.assertIn("Chanca Piedra 500mg", self._necesidad("ácido úrico"))

    def test_frase_original_antes_que_sinonimos(self):
        retencion = self._necesidad("retención de líquidos")
        self.assertLess(retencion.index("Prostageron 60 Cápsulas"),
                        retencion.index("Antigas 40 Tabletas"))
        acido = self._necesidad("ácido úrico")
        self.assertLess(acido.index("A-Úrico 40 Tabletas"),
                        acido.index("Chanca Piedra 500mg"))


if __name__ == "__main__":
    unittest.main()
