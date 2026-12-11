"""Tests de solo lectura para el ranking del chat (punto 1)."""
import asyncio
import sqlite3
import unittest
from unittest.mock import patch

from producto import database, producto


def _fila(nombre, marca, descripcion, para_que_sirve, stock, precio=1.0):
    return (nombre, marca, descripcion, precio, "slug", para_que_sirve,
            None, None, None, None, None, None, None, stock)


class RankingSQLTest(unittest.TestCase):
    """Ejecuta CONSULTA_SQL contra SQLite en memoria (sin Turso)."""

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
            _fila("Nombre Test", "Marca A", "sin coincidencia", "sin necesidad", 0),
            _fila("Producto B", "Test Brand", "sin coincidencia", "sin necesidad", 10),
            _fila("Producto C", "Marca C", "producto test", "sin necesidad", 20),
            _fila("Delta", "Marca D", "estres", "estres", 5),
            _fila("Epsilon", "Marca E", "estres", "estres", 0),
            _fila("Zeta", "Marca Z", "estres", "estres", 5),
            _fila("Eta", "Marca H", "estres", "estres", 5),
            _fila("Gamma", "Marca G", "estres", "sin necesidad", 20),
            _fila("Nervo", "Marca N", "estres oxidativo", "estres oxidativo", 99),
        ]
        self.conn.executemany(
            "INSERT INTO productos VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", filas)
        self.conn.commit()

        async def fake_consultar(sql, parametros):
            return [database._fila_a_dict(row) for row in self.conn.execute(sql, parametros)]

        self.patch = patch.object(database, "_consultar", fake_consultar)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.conn.close()

    def _nombres(self, termino, necesidad=""):
        return [p["nombre"] for p in asyncio.run(database.buscar_producto(termino, necesidad))]

    def test_relevancia_nombre_marca_descripcion(self):
        nombres = self._nombres("test")
        self.assertEqual(nombres, ["Nombre Test", "Producto B", "Producto C"])

    def test_necesidad_stock_nombre_y_oxidativo(self):
        nombres = self._nombres("estres", "estres")
        # Necesidad en para_que_sirve: stock > 0 antes que stock 0; nombre como desempate.
        self.assertEqual(nombres[:4], ["Delta", "Eta", "Zeta", "Epsilon"])
        # Sin coincidencia de necesidad: "estrés oxidativo" queda al final.
        self.assertEqual(nombres[4:], ["Gamma", "Nervo"])

    def test_sql_sin_campos_de_tienda(self):
        for campo in ("foto_url", "video_url", "info_completada", "categoria_id",
                      "star", "superstar"):
            self.assertNotIn(campo, database.CONSULTA_SQL)


class TodosLosTerminosTest(unittest.TestCase):
    """Confirma que producto.py consulta todos los términos de `busqueda`."""

    def setUp(self):
        self._kb = patch.object(producto.comp_kb, "KB_BUSQUEDA", False)
        self._kb.start()
        self.addCleanup(self._kb.stop)

    def test_consulta_todos_los_terminos(self):
        llamadas = []

        async def fake_buscar(termino, necesidad="", presentacion=""):
            llamadas.append(termino)
            return [{
                "nombre": f"Producto {termino}", "marca": "Marca",
                "descripcion": f"descripcion {termino}",
                "para_que_sirve": "estres", "precio": "$1.00",
                "enlace": None, "disponible": True,
            }]

        async def fake_necesidad(necesidad, excluir=None, presentacion=""):
            return [{
                "nombre": f"Necesidad {indice}", "marca": "Marca",
                "descripcion": "estres", "para_que_sirve": "estres",
                "precio": "$1.00", "enlace": None, "disponible": True,
            } for indice in (1, 2)]

        datos = {
            "termino": "", "necesidad": "estrés", "intencion": "producto",
            "requiere_web": False,
            "busqueda": ["mucolipto", "valeriana", "pasiflora", "melatonina"],
            "fallo": False, "limite_diario": False,
        }
        capturado = {}

        def fake_vendedor(mensaje, termino, necesidad, resultados, contexto="",
                          resultados_web=None, requiere_web=False, **kwargs):
            capturado["termino"] = termino
            capturado["nombres"] = [p["nombre"] for p in resultados]
            return "respuesta mock"

        with patch.object(producto, "extraer_termino", return_value=datos), \
             patch.object(producto, "buscar_producto", fake_buscar), \
             patch.object(producto, "buscar_por_necesidad", fake_necesidad), \
             patch.object(producto, "generar_respuesta_vendedor", fake_vendedor):
            respuesta, fase, termino, necesidad, ofrecidos, vigente = asyncio.run(
                producto.ejecutar_busqueda_producto("algo para el estres", "", {}))

        self.assertEqual(llamadas, ["mucolipto", "valeriana", "pasiflora", "melatonina"])
        self.assertEqual(capturado["termino"], "estrés")
        self.assertEqual(len(capturado["nombres"]), 6)
        self.assertEqual((respuesta, fase), ("respuesta mock", "producto"))


if __name__ == "__main__":
    unittest.main()
