"""Modo de prueba: catálogo y enfermedades limitados por IDs (MODO_PRUEBA)."""
import asyncio
import sqlite3
import unittest
from contextlib import ExitStack, contextmanager
from unittest.mock import patch

from core import config
from producto import database as producto_db
from tratamiento import database as tratamiento_db
from venta import database as venta_db


class _BaseSQLite(unittest.TestCase):
    """Base con SQLite en memoria y los helpers de consulta parcheados."""

    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self._crear_esquema()

        async def consultar_producto(sql, parametros):
            filas = self.conn.execute(sql, parametros).fetchall()
            return [producto_db._fila_a_dict(fila) for fila in filas]

        async def consultar_crudo(sql, parametros):
            return self.conn.execute(sql, parametros).fetchall()

        self._patches = [
            patch.object(producto_db, "_consultar", consultar_producto),
            patch.object(producto_db, "_consultar_crudo", consultar_crudo),
            patch.object(tratamiento_db, "_consultar", consultar_crudo),
            patch.object(venta_db, "_consultar", consultar_crudo),
        ]
        for parche in self._patches:
            parche.start()

    def tearDown(self):
        for parche in reversed(self._patches):
            parche.stop()
        self.conn.close()

    @contextmanager
    def _modo(self, activo=True, productos=(213,), enfermedades=(8, 77)):
        modulos = (
            (producto_db, "MODO_PRUEBA", activo),
            (producto_db, "PRUEBA_PRODUCTOS_IDS", list(productos)),
            (tratamiento_db, "MODO_PRUEBA", activo),
            (tratamiento_db, "PRUEBA_PRODUCTOS_IDS", list(productos)),
            (tratamiento_db, "PRUEBA_ENFERMEDADES_IDS", list(enfermedades)),
            (venta_db, "MODO_PRUEBA", activo),
            (venta_db, "PRUEBA_PRODUCTOS_IDS", list(productos)),
        )
        salir = []
        try:
            for modulo, nombre, valor in modulos:
                parche = patch.object(modulo, nombre, valor)
                parche.start()
                salir.append(parche)
            yield
        finally:
            for parche in reversed(salir):
                parche.stop()

    def _crear_esquema(self):
        self.conn.executescript("""
            CREATE TABLE productos (
                id INTEGER PRIMARY KEY,
                nombre_producto TEXT, marca TEXT, descripcion TEXT,
                precio1 REAL, slug TEXT, para_que_sirve TEXT, como_tomar TEXT,
                dosis TEXT, via_administracion TEXT, edad_recomendada TEXT,
                contraindicaciones TEXT, advertencias TEXT, recomendaciones TEXT,
                stock INTEGER, oculto INTEGER
            );
            CREATE TABLE producto_categoria (
                producto_id INTEGER, tipo_promo TEXT, valor_promo REAL,
                descripcion_promo TEXT
            );
            CREATE TABLE enf_enfermedades (
                id INTEGER PRIMARY KEY, nombre TEXT, descripcion TEXT,
                codigo_cie10 TEXT
            );
            CREATE TABLE enf_sintomas (
                id INTEGER PRIMARY KEY, nombre TEXT, peso REAL
            );
            CREATE TABLE enf_enfermedad_sintoma (
                enfermedad_id INTEGER, sintoma_id INTEGER
            );
            CREATE TABLE tratamientos (
                id INTEGER PRIMARY KEY, enfermedad_id INTEGER, nombre TEXT,
                descripcion TEXT, tipo TEXT, duracion_dias INTEGER
            );
            CREATE TABLE tratamiento_productos (
                id INTEGER PRIMARY KEY, tratamiento_id INTEGER,
                producto_id INTEGER, dosis TEXT, frecuencia TEXT,
                duracion_dias INTEGER, orden INTEGER
            );
            CREATE TABLE enf_enfermedad_precaucion (
                id INTEGER PRIMARY KEY, enfermedad_id INTEGER, precaucion TEXT
            );
        """)

        productos = [
            (213, "Producto Permitido", "Marca Prueba", "ficha permitida prueba",
             10.0, "permitido", "prueba", "tomar", "", "", "18+", "", "", "", 10, 0),
            (999, "Producto Excluido", "Marca Prueba", "ficha excluida prueba",
             20.0, "excluido", "prueba", "tomar", "", "", "18+", "", "", "", 10, 0),
            (998, "Zanahoria Excluida", "Marca Prueba", "ficha excluida prueba",
             30.0, "zanahoria-excluida", "prueba", "tomar", "", "", "18+", "", "", "", 10, 0),
        ]
        self.conn.executemany(
            "INSERT INTO productos VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", productos)

        self.conn.execute(
            "INSERT INTO enf_sintomas VALUES (1, 'síntoma de prueba', 10)")
        self.conn.executemany(
            "INSERT INTO enf_enfermedades VALUES (?,?,?,?)",
            [(8, "Enfermedad Ocho", "Descripción 8", "A08"),
             (77, "Enfermedad Setenta y Siete", "Descripción 77", "A77"),
             (99, "Enfermedad Excluida", "Descripción 99", "A99")])
        self.conn.executemany(
            "INSERT INTO enf_enfermedad_sintoma VALUES (?,?)",
            [(8, 1), (77, 1), (99, 1)])
        self.conn.executemany(
            "INSERT INTO tratamientos VALUES (?,?,?,?,?,?)",
            [(1, 8, "Protocolo Ocho", "Protocolo", "curativo", 30),
             (2, 77, "Protocolo Setenta y Siete", "Protocolo", "curativo", 30),
             (3, 99, "Protocolo Excluido", "Protocolo", "curativo", 30)])
        self.conn.executemany(
            "INSERT INTO tratamiento_productos VALUES (?,?,?,?,?,?,?)",
            [(1, 1, 213, "1 vez", "al día", 30, 1),
             (2, 1, 999, "2 veces", "al día", 30, 2),
             (3, 2, 213, "1 vez", "al día", 30, 1),
             (4, 2, 998, "2 veces", "al día", 30, 2),
             (5, 3, 999, "1 vez", "al día", 30, 1)])
        self.conn.commit()


class ProductoModoPruebaTest(_BaseSQLite):
    def test_busqueda_excluye_productos_fuera_de_la_lista(self):
        with self._modo(activo=True):
            nombres = [p["nombre"] for p in asyncio.run(
                producto_db.buscar_producto("Producto"))]
            por_necesidad = [p["nombre"] for p in asyncio.run(
                producto_db.buscar_por_necesidad("prueba"))]

        self.assertEqual(nombres, ["Producto Permitido"])
        self.assertEqual(por_necesidad, ["Producto Permitido"])

    def test_reintento_aproximado_tambien_respeta_el_filtro(self):
        with self._modo(activo=True):
            resultados = asyncio.run(producto_db.buscar_producto("Zanahoria Excluida"))

        self.assertEqual(resultados, [])

    def test_menciona_producto_no_detecta_fuera_de_la_lista(self):
        with self._modo(activo=True):
            activo = asyncio.run(producto_db.menciona_producto("Zanahoria Excluida"))
        with self._modo(activo=False):
            apagado = asyncio.run(producto_db.menciona_producto("Zanahoria Excluida"))

        self.assertFalse(activo)
        self.assertTrue(apagado)

    def test_modo_apagado_mantiene_el_comportamiento(self):
        with self._modo(activo=False):
            nombres = [p["nombre"] for p in asyncio.run(
                producto_db.buscar_producto("Producto"))]

        self.assertEqual(sorted(nombres), ["Producto Excluido", "Producto Permitido"])


class TratamientoModoPruebaTest(_BaseSQLite):
    def test_solo_devuelve_enfermedades_8_y_77(self):
        with self._modo(activo=True):
            enfermedades = asyncio.run(tratamiento_db.buscar_enfermedades([1]))

        self.assertEqual([e["id"] for e in enfermedades], [8, 77])

    def test_productos_del_tratamiento_respetan_el_filtro(self):
        with self._modo(activo=True):
            tratamientos = asyncio.run(tratamiento_db.buscar_tratamientos([8]))

        productos = tratamientos[8][0]["productos"]
        self.assertEqual([p["id"] for p in productos], [213])

    def test_modo_apagado_mantiene_el_comportamiento(self):
        with self._modo(activo=False):
            enfermedades = asyncio.run(tratamiento_db.buscar_enfermedades([1]))
            tratamientos = asyncio.run(tratamiento_db.buscar_tratamientos([8]))

        self.assertEqual([e["id"] for e in enfermedades], [99, 8, 77])
        self.assertEqual([p["id"] for p in tratamientos[8][0]["productos"]],
                         [213, 999])


class VentaModoPruebaTest(_BaseSQLite):
    def test_carga_descarta_productos_fuera_de_la_lista_con_warning(self):
        with self._modo(activo=True):
            with self.assertLogs("salus.venta.database", level="WARNING") as logs:
                productos = asyncio.run(venta_db.cargar_productos([
                    {"producto_id": 213, "cantidad": 1},
                    {"producto_id": 999, "cantidad": 2},
                ]))

        self.assertEqual([p["id"] for p in productos], [213])
        self.assertTrue(any("fuera de MODO_PRUEBA" in linea for linea in logs.output))

    def test_descarta_producto_aunque_llegue_del_detalle(self):
        async def resolver(items):
            return [(213, 1), (999, 2)]

        async def detalles(ids):
            return [
                {"id": 213, "nombre": "Producto Permitido", "precio1": 10.0,
                 "slug": "permitido", "stock": 10, "oculto": 0,
                 "disponible": True, "tipo_promo": None, "valor_promo": None,
                 "descripcion_promo": ""},
                {"id": 999, "nombre": "Producto Excluido", "precio1": 20.0,
                 "slug": "excluido", "stock": 10, "oculto": 0,
                 "disponible": True, "tipo_promo": None, "valor_promo": None,
                 "descripcion_promo": ""},
            ]

        with self._modo(activo=True), \
             patch.object(venta_db, "_resolver_items", resolver), \
             patch.object(venta_db, "_cargar_detalles", detalles):
            with self.assertLogs("salus.venta.database", level="WARNING") as logs:
                productos = asyncio.run(venta_db.cargar_productos([
                    {"producto_id": 213, "cantidad": 1},
                    {"producto_id": 999, "cantidad": 2},
                ]))

        self.assertEqual([p["id"] for p in productos], [213])
        self.assertTrue(any("999" in linea and "MODO_PRUEBA" in linea
                            for linea in logs.output))

    def test_modo_apagado_mantiene_el_comportamiento(self):
        with self._modo(activo=False):
            productos = asyncio.run(venta_db.cargar_productos([
                {"producto_id": 213, "cantidad": 1},
                {"producto_id": 999, "cantidad": 2},
            ]))

        self.assertEqual([p["id"] for p in productos], [213, 999])


class ConfigModoPruebaTest(unittest.TestCase):
    @contextmanager
    def _config(self, modo=True, productos=(213,), enfermedades=(8,)):
        with ExitStack() as stack:
            for modulo, nombre, valor in (
                    (config, "API_KEYS", ["key"]),
                    (config, "TURSO_URL", "https://db"),
                    (config, "TURSO_TOKEN", "token"),
                    (config, "SECRET_KEY", "secret"),
                    (config, "MODO_PRUEBA", modo),
                    (config, "PRUEBA_PRODUCTOS_IDS", list(productos)),
                    (config, "PRUEBA_ENFERMEDADES_IDS", list(enfermedades))):
                stack.enter_context(patch.object(modulo, nombre, valor))
            yield

    def test_falla_si_falta_la_lista_de_productos(self):
        with self._config(productos=[], enfermedades=[8]):
            with self.assertRaises(EnvironmentError) as ctx:
                config.validar_config()

        self.assertIn("PRUEBA_PRODUCTOS_IDS", str(ctx.exception))

    def test_falla_si_falta_la_lista_de_enfermedades(self):
        with self._config(productos=[213], enfermedades=[]):
            with self.assertRaises(EnvironmentError) as ctx:
                config.validar_config()

        self.assertIn("PRUEBA_ENFERMEDADES_IDS", str(ctx.exception))

    def test_log_info_al_arrancar(self):
        with self._config(productos=[213, 229], enfermedades=[8]):
            with self.assertLogs("salus.config", level="INFO") as logs:
                config.validar_config()

        self.assertTrue(any("MODO_PRUEBA activo: 2 productos, 1 enfermedades" in linea
                            for linea in logs.output))

    def test_modo_apagado_no_exige_listas(self):
        with self._config(modo=False, productos=[], enfermedades=[]):
            config.validar_config()


if __name__ == "__main__":
    unittest.main()
