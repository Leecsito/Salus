"""Tests de la base de conocimiento de condiciones (KB)."""
import asyncio
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from asesoria import asesoria
from atencion import atencion
from core import kb as core_kb
from producto import kb as producto_kb
from producto import producto
from scripts import kb_migracion as mig


def _producto(nombre, producto_id, stock=10, oculto=0, precio=1.0):
    return {
        "nombre": nombre,
        "marca": "Marca",
        "descripcion": "ficha",
        "para_que_sirve": "ficha",
        "precio": f"${precio:.2f}",
        "enlace": f"https://x/{producto_id}",
        "disponible": stock > 0,
    }


class NormalizacionKbTest(unittest.TestCase):
    def test_normaliza_tildes_signos_y_espacios(self):
        self.assertEqual(
            core_kb.normalizar("  Estreñimiento, ACIDEZ!!  "),
            "estrenimiento acidez")
        self.assertEqual(core_kb.normalizar("Próstata"), "prostata")

    def test_quita_relleno_conversacional(self):
        self.assertEqual(core_kb.quitar_relleno("algo para la gastritis"),
                         "gastritis")
        self.assertEqual(core_kb.quitar_relleno("problemas de próstata"),
                         "prostata")
        self.assertEqual(core_kb.quitar_relleno("me arde el estómago"),
                         "estomago")

    def test_pide_tratamiento_y_negacion(self):
        self.assertTrue(core_kb.pide_tratamiento("quiero un tratamiento"))
        self.assertTrue(core_kb.pide_tratamiento("dame un plan natural"))
        self.assertFalse(core_kb.pide_tratamiento("no quiero tratamiento"))
        self.assertFalse(core_kb.pide_tratamiento("busco un producto"))


class CoincidenciaAliasTest(unittest.TestCase):
    def _filas(self):
        return [
            {"condicion_id": 1, "nombre": "acidez o agruras", "tipo": "sintoma",
             "nombre_norm": "acidez o agruras",
             "alias_norm": "me arde el estomago"},
            {"condicion_id": 1, "nombre": "acidez o agruras", "tipo": "sintoma",
             "nombre_norm": "acidez o agruras", "alias_norm": "acidez"},
            {"condicion_id": 2, "nombre": "Gastritis", "tipo": "enfermedad",
             "nombre_norm": "gastritis", "alias_norm": "dolor de estomago"},
            {"condicion_id": 3, "nombre": "nicturia", "tipo": "sintoma",
             "nombre_norm": "nicturia", "alias_norm": "orino mucho en la noche"},
        ]

    def test_frase_completa_gana_a_palabra_suelta(self):
        elegidas = core_kb.elegir_condiciones(
            "me arde el estómago", self._filas())
        self.assertEqual([c["nombre"] for c in elegidas], ["acidez o agruras"])

    def test_frase_de_nicturia(self):
        elegidas = core_kb.elegir_condiciones(
            "orino mucho en la noche", self._filas())
        self.assertEqual([c["nombre"] for c in elegidas], ["nicturia"])

    def test_alias_generico_no_dispara_condicion(self):
        filas = [{"condicion_id": 1, "nombre": "dolor de garganta",
                  "tipo": "sintoma", "nombre_norm": "dolor de garganta",
                  "alias_norm": "ardor"}]
        self.assertEqual(core_kb.elegir_condiciones("me arde", filas), [])

    def test_tokens_sin_orden(self):
        filas = [{"condicion_id": 1, "nombre": "dolor en las articulaciones",
                  "tipo": "sintoma", "nombre_norm": "dolor en las articulaciones",
                  "alias_norm": "articulaciones dolor"}]
        elegidas = core_kb.elegir_condiciones("dolor de articulaciones", filas)
        self.assertEqual(len(elegidas), 1)


class _BaseKbSQLite(unittest.TestCase):
    """SQLite en memoria con las tablas que consulta producto/kb.py."""

    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript("""
            CREATE TABLE productos (
                nombre_producto TEXT, marca TEXT, descripcion TEXT,
                precio1 REAL, slug TEXT, para_que_sirve TEXT, como_tomar TEXT,
                dosis TEXT, via_administracion TEXT, edad_recomendada TEXT,
                contraindicaciones TEXT, advertencias TEXT, recomendaciones TEXT,
                stock INTEGER, oculto INTEGER, id INTEGER PRIMARY KEY
            );
            CREATE TABLE kb_condiciones (
                id INTEGER PRIMARY KEY, nombre TEXT, nombre_norm TEXT,
                tipo TEXT, area TEXT, cie10 TEXT, enfermedad_id INTEGER,
                sintoma_id INTEGER, activo INTEGER DEFAULT 1
            );
            CREATE TABLE kb_condicion_alias (
                condicion_id INTEGER, alias TEXT, alias_norm TEXT
            );
            CREATE TABLE kb_producto_condicion (
                producto_id INTEGER, condicion_id INTEGER, rol TEXT,
                prioridad INTEGER, fuente TEXT, verificado INTEGER, nota TEXT,
                PRIMARY KEY (producto_id, condicion_id)
            );
            CREATE TABLE enf_enfermedad_sintoma (
                enfermedad_id INTEGER, sintoma_id INTEGER
            );
        """)
        self.patch = patch.object(producto_kb, "_consultar",
                                  self._consultar)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    async def _consultar(self, sql, parametros):
        return self.conn.execute(sql, parametros).fetchall()

    def _producto(self, nombre, producto_id, stock=10, oculto=0):
        self.conn.execute(
            "INSERT INTO productos VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (nombre, "Marca", "ficha", 1.0, f"slug-{producto_id}", "ficha",
             "", "", "", "", "", "", "", stock, oculto, producto_id))

    def _condicion(self, condicion_id, nombre, tipo="sintoma",
                   enfermedad_id=None, sintoma_id=None):
        self.conn.execute(
            "INSERT INTO kb_condiciones VALUES (?,?,?,?,?,?,?,?,1)",
            (condicion_id, nombre, core_kb.normalizar(nombre), tipo, "", None,
             enfermedad_id, sintoma_id))

    def _alias(self, condicion_id, alias):
        self.conn.execute(
            "INSERT INTO kb_condicion_alias VALUES (?,?,?)",
            (condicion_id, alias, core_kb.normalizar(alias)))

    def _relacion(self, producto_id, condicion_id, rol="principal",
                  prioridad=10, fuente="ficha", verificado=0):
        self.conn.execute(
            "INSERT INTO kb_producto_condicion VALUES (?,?,?,?,?,?,?)",
            (producto_id, condicion_id, rol, prioridad, fuente, verificado, ""))

    def _buscar(self, texto):
        return asyncio.run(producto_kb.buscar_por_kb(texto))


class RankingKbTest(_BaseKbSQLite):
    def setUp(self):
        super().setUp()
        self._condicion(1, "Gastritis", "enfermedad")
        self._alias(1, "gastritis")
        self._producto("Verificado", 1, stock=0)
        self._producto("Principal Prioridad 1", 2)
        self._producto("Apoyo Prioridad 1", 3)
        self._producto("Principal Prioridad 2", 4)
        self._producto("Previo Prioridad Alta", 5)
        self._relacion(1, 1, "principal", 10, "negocio", 1)
        self._relacion(2, 1, "principal", 1, "ficha", 0)
        self._relacion(3, 1, "apoyo", 1, "ficha", 0)
        self._relacion(4, 1, "principal", 2, "ficha", 0)
        self._relacion(5, 1, "principal", 999, "tratamiento_previo", 0)

    def test_orden_verificado_fuente_rol_prioridad_stock(self):
        productos, condiciones = self._buscar("gastritis")
        self.assertEqual([p["nombre"] for p in productos],
                         ["Verificado", "Principal Prioridad 2",
                          "Principal Prioridad 1", "Apoyo Prioridad 1",
                          "Previo Prioridad Alta"])
        self.assertEqual(condiciones[0]["nombre"], "Gastritis")

    def test_tratamiento_previo_nunca_gana_a_ficha(self):
        productos, _ = self._buscar("gastritis")
        nombres = [p["nombre"] for p in productos]
        self.assertLess(nombres.index("Apoyo Prioridad 1"),
                        nombres.index("Previo Prioridad Alta"))

    def test_sin_alias_devuelve_vacio(self):
        productos, condiciones = self._buscar("una consulta sin condición")
        self.assertEqual(productos, [])
        self.assertEqual(condiciones, [])

    def test_condicion_expone_sus_alias_para_el_respaldo(self):
        self._alias(1, "ardor de estomago")
        _, condiciones = self._buscar("gastritis")
        self.assertIn("ardor de estomago", condiciones[0]["aliases"])


class ModoPruebaYOcultoKbTest(_BaseKbSQLite):
    def setUp(self):
        super().setUp()
        self._condicion(1, "Gastritis", "enfermedad")
        self._alias(1, "gastritis")
        self._producto("Visible", 1)
        self._producto("Oculto", 2, oculto=1)
        self._producto("Fuera de modo", 3)
        for producto_id in (1, 2, 3):
            self._relacion(producto_id, 1, "principal", 10, "negocio", 1)

    def test_modo_prueba_y_oculto(self):
        with patch.object(producto_kb, "MODO_PRUEBA", True), \
             patch.object(producto_kb, "PRUEBA_PRODUCTOS_IDS", [1, 2]), \
             patch.object(producto_kb, "KB_INCLUIR_OCULTOS", False):
            productos, _ = self._buscar("gastritis")
        self.assertEqual([p["nombre"] for p in productos], ["Visible"])

    def test_ocultos_incluidos_por_defecto_en_chat(self):
        with patch.object(producto_kb, "MODO_PRUEBA", True), \
             patch.object(producto_kb, "PRUEBA_PRODUCTOS_IDS", [1, 2]), \
             patch.object(producto_kb, "KB_INCLUIR_OCULTOS", True):
            productos, _ = self._buscar("gastritis")
        self.assertEqual(sorted(p["nombre"] for p in productos),
                         ["Oculto", "Visible"])


class NicturiaKbTest(_BaseKbSQLite):
    def setUp(self):
        super().setUp()
        self._condicion(1, "Prostatitis", "enfermedad", enfermedad_id=77)
        self._alias(1, "problemas de próstata")
        self._condicion(2, "nicturia", "sintoma", sintoma_id=809)
        self._alias(2, "orino mucho en la noche")
        self._producto("Thera Prost", 232)
        self._relacion(232, 1, "principal", 10, "negocio", 1)
        self.conn.execute(
            "INSERT INTO enf_enfermedad_sintoma VALUES (77, 809)")

    def test_sintoma_sin_producto_usa_enfermedad_padre(self):
        productos, condiciones = self._buscar("orino mucho en la noche")
        self.assertEqual([p["nombre"] for p in productos], ["Thera Prost"])
        self.assertEqual(productos[0]["_kb_grupo"], "inferido")
        self.assertIn("nicturia", [c["nombre"] for c in condiciones])


class FusionYFrasesTest(unittest.TestCase):
    def test_fusion_mueve_alias_y_conserva_metadatos(self):
        condiciones = {
            "fatiga": {"nombre": "fatiga", "nombre_norm": "fatiga",
                       "tipo": "sintoma", "area": None, "cie10": None,
                       "enfermedad_id": None, "sintoma_id": 29},
            "fatiga cronica": {"nombre": "Fatiga Crónica",
                               "nombre_norm": "fatiga cronica",
                               "tipo": "enfermedad", "area": "Estrés",
                               "cie10": None, "enfermedad_id": 51,
                               "sintoma_id": 195},
            "anemia": {"nombre": "Anemia", "nombre_norm": "anemia",
                       "tipo": "enfermedad", "area": None, "cie10": None,
                       "enfermedad_id": 115, "sintoma_id": None},
            "anemia y fatiga": {"nombre": "anemia y fatiga",
                                "nombre_norm": "anemia y fatiga",
                                "tipo": "sintoma", "area": None, "cie10": None,
                                "enfermedad_id": None, "sintoma_id": 8},
        }
        aliases = {
            "fatiga": [{"alias": "fatiga", "alias_norm": "fatiga"}],
            "fatiga cronica": [{"alias": "Fatiga Crónica",
                                "alias_norm": "fatiga cronica"}],
            "anemia": [{"alias": "Anemia", "alias_norm": "anemia"}],
            "anemia y fatiga": [
                {"alias": "anemia", "alias_norm": "anemia"},
                {"alias": "anemia y fatiga", "alias_norm": "anemia y fatiga"},
            ],
        }
        mig._fusionar_condiciones(condiciones, aliases,
                                  {"enfermedad_sintoma": [[2, 8]]})
        self.assertNotIn("fatiga cronica", condiciones)
        self.assertNotIn("anemia y fatiga", condiciones)
        self.assertIn("anemia", condiciones)
        self.assertEqual(condiciones["fatiga"]["enfermedad_id"], 51)
        normas = {a["alias_norm"] for a in aliases["fatiga"]}
        self.assertIn("fatiga cronica", normas)
        self.assertIn("anemia y fatiga", normas)
        self.assertNotIn("anemia", normas)

    def test_fusiones_nuevas_declaradas(self):
        for origen, destino in (
                ("dolores de cabeza", "dolor de cabeza"),
                ("dolor articular", "dolor en las articulaciones"),
                ("dolores articulares", "dolor en las articulaciones"),
                ("dificultad para dormir", "insomnio"),
                ("dificultad para conciliar el sueno", "insomnio"),
                ("problemas de sueno", "insomnio")):
            self.assertEqual(mig.FUSIONES_CONDICIONES[origen], destino)

    def test_frases_excluidas_no_justifican_relacion(self):
        for frase in ("La manzanilla se usa tradicionalmente",
                      "El jengibre se usa tradicionalmente",
                      "El tulsi se usa tradicionalmente",
                      "El magnesio contribuye"):
            self.assertTrue(any(frase in f for f in mig.FRASES_RELLENO_EXCLUIDAS))
        texto = mig.normalizar(
            "Aporta vitaminas y minerales que complementan una alimentación "
            "equilibrada. Ayuda a la gastritis.")
        limpio = mig._sin_frases_relleno(texto)
        self.assertNotIn("vitaminas", limpio)
        self.assertIn("gastritis", limpio)

    def test_rol_por_primera_oracion(self):
        producto = {"nombre": "Strestop Gotas 60 ml",
                    "para": "Para adultos, combina valeriana y es "
                            "coadyuvante en síntomas de estrés y nerviosismo. "
                            "Otra frase."}
        self.assertEqual(
            mig._rol_ficha(producto, [{"alias": "estrés",
                                       "alias_norm": "estres"}]),
            "principal")
        generico = {"nombre": "Producto X",
                    "para": "Aporta vitaminas y minerales. Ayuda al estrés."}
        self.assertEqual(
            mig._rol_ficha(generico, [{"alias": "estrés",
                                       "alias_norm": "estres"}]),
            "apoyo")
        self.assertEqual(
            mig._primera_oracion("Primera frase. Segunda frase."),
            "Primera frase.")


class FavioPrioridadTest(_BaseKbSQLite):
    def setUp(self):
        super().setUp()
        self._condicion(1, "Gastritis", "enfermedad")
        self._alias(1, "gastritis")
        self._producto("Gastriten Gotas 60ml", 277)
        self._producto("Digestyc 30 Sobres", 639)
        self._relacion(277, 1, "principal", 10, "negocio", 1)
        self._relacion(639, 1, "apoyo", 5, "negocio", 1)

    def test_gastriten_gana_a_digestyc(self):
        productos, _ = self._buscar("gastritis")
        nombres = [p["nombre"] for p in productos]
        self.assertLess(nombres.index("Gastriten Gotas 60ml"),
                        nombres.index("Digestyc 30 Sobres"))


class ReglasGeneralesTest(unittest.TestCase):
    def test_terminos_genericos_no_crean_relacion_solteros(self):
        for termino in ("infeccion", "nervios", "tension", "sensibilidad",
                        "fatiga", "cansancio", "deshidratacion",
                        "inflamacion", "dolor"):
            self.assertIn(termino, mig.TERMINOS_GENERICOS_RELACION)
        self.assertNotIn("infeccion urinaria", mig.TERMINOS_GENERICOS_RELACION)
        self.assertNotIn("dolor de cabeza", mig.TERMINOS_GENERICOS_RELACION)

    def test_productos_no_orales_y_veterinarios(self):
        self.assertEqual(mig._producto_no_oral("Shampoo de Manzanilla", "Tópica"),
                         (True, False))
        self.assertEqual(mig._producto_no_oral("Jabón de Sábila", "Oral"),
                         (True, False))
        self.assertEqual(mig._producto_no_oral("Crema X", "Tópica"),
                         (True, False))
        self.assertEqual(mig._producto_no_oral("UbreSan 500 ml", "Oral"),
                         (True, True))
        self.assertEqual(mig._producto_no_oral("Cápsulas X", "Oral"),
                         (False, False))

    def test_tos_productiva_no_es_tos_seca(self):
        self.assertTrue(mig._es_tos_productiva(
            "Ayuda a fluidificar y expulsar la flema en casos de tos."))
        self.assertTrue(mig._es_tos_productiva("Expectorante para la mucosidad."))
        self.assertFalse(mig._es_tos_productiva("Alivia la tos seca e irritativa."))

    def test_filtro_tos_productiva_e_infeccion_urinaria(self):
        condiciones = [
            {"nombre_norm": "tos", "nombre": "tos"},
            {"nombre_norm": "tos seca", "nombre": "tos seca"},
        ]
        filtradas = core_kb.filtrar_condiciones_especiales(
            "tengo tos con flema", condiciones)
        self.assertEqual([c["nombre"] for c in filtradas], ["tos"])
        condiciones = [
            {"nombre_norm": "infeccion del tracto urinario itu",
             "nombre": "Infección del tracto urinario (ITU)"},
            {"nombre_norm": "infeccion secundaria",
             "nombre": "infección secundaria"},
            {"nombre_norm": "infeccion respiratoria aguda",
             "nombre": "infección respiratoria aguda"},
        ]
        filtradas = core_kb.filtrar_condiciones_especiales(
            "tengo infección urinaria", condiciones)
        self.assertEqual([c["nombre_norm"] for c in filtradas],
                         ["infeccion del tracto urinario itu"])

    def test_alias_nuevos(self):
        articulaciones = {mig.normalizar(a) for a in
                          mig.ALIAS_GENERICOS[mig.normalizar(
                              "dolor en las articulaciones")]}
        self.assertIn("artritis", articulaciones)
        self.assertIn("artrosis", articulaciones)
        prostatico = {mig.normalizar(a) for a in
                      mig.ALIAS_GENERICOS[mig.normalizar("prostatitis")]}
        self.assertIn("salud prostatica", prostatico)
        self.assertIn("prostatico", prostatico)
        itu = {mig.normalizar(a) for a in
               mig.ALIAS_GENERICOS[mig.normalizar(
                   "infección del tracto urinario (itu)")]}
        self.assertIn("tracto urinario", itu)
        self.assertIn("vias urinarias", itu)
        nicturia = {mig.normalizar(a) for a in
                    mig.ALIAS_GENERICOS[mig.normalizar("nicturia")]}
        self.assertIn("levantarse en la noche a orinar", nicturia)


class IntencionAjusteTest(unittest.TestCase):
    def test_compra_explicita_y_pedido_de_info(self):
        self.assertEqual(
            producto._ajustar_intencion("mándame el link del frasco", "venta"),
            "producto")
        self.assertEqual(
            producto._ajustar_intencion("cuánto cuesta el frasco", "venta"),
            "producto")
        self.assertEqual(
            producto._ajustar_intencion("me llevo dos frascos", "producto"),
            "venta")
        self.assertEqual(
            producto._ajustar_intencion("lo compro", "producto"), "venta")
        self.assertEqual(
            producto._ajustar_intencion("quiero ver opciones", "producto"),
            "producto")


class FlagKbTest(unittest.TestCase):
    def test_apagada_no_consulta_turso(self):
        with patch.object(producto_kb, "KB_BUSQUEDA", False), \
             patch.object(producto_kb, "_consultar",
                          side_effect=AssertionError("no debe consultar")):
            productos, condiciones = asyncio.run(
                producto_kb.buscar_por_kb("gastritis"))
        self.assertEqual((productos, condiciones), ([], []))

    def test_formato_maximo_tres_y_oferta_historial(self):
        productos = [_producto(f"Producto {i}", i) for i in range(1, 6)]
        texto = producto_kb.formatear_recomendacion(
            productos, [{"nombre": "Gastritis"}], maximo=3)
        self.assertIn("Producto 1", texto)
        self.assertIn("Producto 3", texto)
        self.assertNotIn("Producto 4", texto)
        self.assertIn("historial", texto.lower())


class FlujoKbTest(unittest.TestCase):
    def test_atencion_pasa_a_asesoria_con_productos(self):
        productos = [_producto("Biogastrin", 229), _producto("Carbon", 213),
                     _producto("Gastriten", 277), _producto("Otro", 300)]
        condiciones = [{"nombre": "acidez o agruras"}]
        with patch.object(atencion.comp_kb, "KB_BUSQUEDA", True), \
             patch.object(atencion.comp_kb, "buscar_por_kb",
                          new=AsyncMock(return_value=(productos, condiciones))), \
             patch.object(atencion, "llamar_groq",
                          side_effect=AssertionError("no debe llamar al LLM")):
            respuesta, fase, _ = atencion.responder("me arde el estómago", [])
        self.assertEqual(fase, "asesoria")
        self.assertIn("Biogastrin", respuesta)
        self.assertIn("Gastriten", respuesta)
        self.assertNotIn("Otro", respuesta)
        self.assertIn("historial", respuesta.lower())
        self.assertNotIn("qué te gustaría", respuesta.lower())

    def test_atencion_pedido_explicito_sigue_en_producto(self):
        producto_mock = ("producto de prueba", "producto", [])
        with patch.object(atencion.comp_kb, "KB_BUSQUEDA", True), \
             patch.object(atencion.comp_kb, "buscar_por_kb",
                          side_effect=AssertionError("no debe buscar en KB")), \
             patch.object(atencion, "responder_producto",
                          return_value=producto_mock) as responder:
            respuesta, fase, _ = atencion.responder(
                "algo para la gastritis", [])
        self.assertEqual((respuesta, fase), producto_mock[:2])
        self.assertEqual(responder.call_count, 1)

    def test_atencion_tratamiento_va_a_historial(self):
        with patch.object(atencion.comp_kb, "buscar_por_kb",
                          side_effect=AssertionError("no debe buscar")), \
             patch.object(atencion, "llamar_groq",
                          side_effect=AssertionError("no debe llamar al LLM")):
            respuesta, fase, _ = atencion.responder(
                "quiero un tratamiento para la próstata", [])
        self.assertEqual(fase, "historial")
        self.assertIn("historial", respuesta.lower())

    def test_asesoria_tratamiento_va_a_historial(self):
        with patch.object(asesoria, "llamar_groq",
                          side_effect=AssertionError("no debe llamar al LLM")):
            respuesta, fase, _ = asesoria.responder(
                "sí, quiero un tratamiento", [])
        self.assertEqual(fase, "historial")
        self.assertIn("historial", respuesta.lower())

    def test_asesoria_usa_kb_para_condicion_no_lexica(self):
        productos = [_producto("Biogastrin", 229)]
        condiciones = [{"nombre": "acidez o agruras"}]
        with patch.object(asesoria.comp_kb, "KB_BUSQUEDA", True), \
             patch.object(asesoria.comp_kb, "buscar_por_kb",
                          new=AsyncMock(return_value=(productos, condiciones))), \
             patch.object(asesoria, "llamar_groq",
                          side_effect=AssertionError("no debe llamar al LLM")):
            respuesta, fase, _ = asesoria.responder("tengo ardor", [])
        self.assertEqual(fase, "asesoria")
        self.assertIn("Biogastrin", respuesta)

    def test_producto_cae_a_busqueda_por_ficha_si_kb_no_tiene(self):
        producto_dict = _producto("Gastriten", 277)
        datos = {
            "termino": "gastritis", "necesidad": "gastritis",
            "intencion": "producto", "requiere_web": False, "busqueda": [],
            "fallo": False, "limite_diario": False,
        }
        with patch.object(producto.comp_kb, "KB_BUSQUEDA", True), \
             patch.object(producto.comp_kb, "buscar_por_kb",
                          new=AsyncMock(return_value=([], []))), \
             patch.object(producto, "extraer_termino", return_value=datos), \
             patch.object(producto, "buscar_producto",
                          new=AsyncMock(return_value=[producto_dict])) as buscar, \
             patch.object(producto, "buscar_por_necesidad",
                          new=AsyncMock(return_value=[])), \
             patch.object(producto, "generar_respuesta_vendedor",
                          return_value="respuesta ficha"):
            respuesta, fase, termino, _, _, _ = asyncio.run(
                producto.ejecutar_busqueda_producto("tengo gastritis", "", {}))
        self.assertEqual(respuesta, "respuesta ficha")
        self.assertEqual(fase, "producto")
        self.assertEqual(termino, "gastritis")
        self.assertTrue(buscar.await_count >= 1)

    def test_producto_con_termino_explicito_no_usa_kb(self):
        producto_dict = _producto("Ural-Bph", 767)
        datos = {
            "termino": "próstata", "necesidad": "próstata",
            "intencion": "producto", "requiere_web": False, "busqueda": [],
            "fallo": False, "limite_diario": False,
        }
        with patch.object(producto.comp_kb, "KB_BUSQUEDA", True), \
             patch.object(producto.comp_kb, "buscar_por_kb",
                          side_effect=AssertionError("término explícito no usa KB")), \
             patch.object(producto, "extraer_termino", return_value=datos), \
             patch.object(producto, "buscar_producto",
                          new=AsyncMock(return_value=[producto_dict])), \
             patch.object(producto, "buscar_por_necesidad",
                          new=AsyncMock(return_value=[])), \
             patch.object(producto, "generar_respuesta_vendedor",
                          return_value="respuesta ficha"):
            respuesta, fase, _, _, _, _ = asyncio.run(
                producto.ejecutar_busqueda_producto(
                    "tienen algo para la próstata", "", {}))
        self.assertEqual((respuesta, fase), ("respuesta ficha", "producto"))

    def test_producto_no_consulta_kb_si_flag_apagado(self):
        datos = {
            "termino": "gastritis", "necesidad": "gastritis",
            "intencion": "producto", "requiere_web": False, "busqueda": [],
            "fallo": False, "limite_diario": False,
        }
        producto_dict = _producto("Gastriten", 277)
        with patch.object(producto.comp_kb, "KB_BUSQUEDA", False), \
             patch.object(producto.comp_kb, "buscar_por_kb",
                          side_effect=AssertionError("KB apagada")), \
             patch.object(producto, "extraer_termino", return_value=datos), \
             patch.object(producto, "buscar_producto",
                          new=AsyncMock(return_value=[producto_dict])), \
             patch.object(producto, "buscar_por_necesidad",
                          new=AsyncMock(return_value=[])), \
             patch.object(producto, "generar_respuesta_vendedor",
                          return_value="respuesta ficha"):
            respuesta, fase, _, _, _, _ = asyncio.run(
                producto.ejecutar_busqueda_producto("tengo gastritis", "", {}))
        self.assertEqual((respuesta, fase), ("respuesta ficha", "producto"))


class RecomendacionAtencionTest(unittest.TestCase):
    def test_respuesta_no_pregunta_que_te_gustaria(self):
        productos = [_producto("Uno", 1), _producto("Dos", 2)]
        texto = producto_kb.formatear_recomendacion(
            productos, [{"nombre": "Prostatitis"}])
        self.assertNotIn("qué te gustaría", texto.lower())
        self.assertIn("Prostatitis", texto)
        self.assertIn("historial", texto.lower())


if __name__ == "__main__":
    unittest.main()
