"""Respaldo por ficha: solo productos relevantes por frase (MODO_PRUEBA)."""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from producto import database, producto


def _p(nombre, para="", descripcion="", producto_id=1):
    return {
        "id": producto_id,
        "nombre": nombre,
        "marca": "Marca",
        "descripcion": descripcion or para,
        "para_que_sirve": para,
        "precio": "$1.00",
        "enlace": f"https://x/{producto_id}",
        "disponible": True,
    }


class FiltroFichaTest(unittest.TestCase):
    def test_frase_completa_en_nombre_para_o_descripcion(self):
        self.assertTrue(database.ficha_contiene_frase(
            _p("Hongos Stop", "hongos en la piel"), "hongos en la piel"))
        self.assertTrue(database.ficha_contiene_frase(
            _p("Jarabe", "", "alivio de tos con flema"), "tos con flema"))
        self.assertTrue(database.ficha_contiene_frase(
            _p("Caída del cabello total", "cabello"), "caída del cabello"))

    def test_palabra_generica_no_alcanza(self):
        for frase in ("piel", "tos", "dolor", "vitamina"):
            self.assertFalse(database.ficha_contiene_frase(
                _p("Producto", frase), frase), frase)

    def test_subcadena_no_alcanza(self):
        # "tos" está dentro de "alimentos", pero no es una palabra completa.
        self.assertFalse(database.ficha_contiene_frase(
            _p("Complejo B", "transforman los alimentos en energía"), "tos"))

    def test_filtrar_solo_deja_coincidencias_de_frase(self):
        productos = [
            _p("Fungicida", "hongos en la piel", producto_id=1),
            _p("Genérico piel", "piel", producto_id=2),
            _p("Complejo B", "transforman los alimentos en energía", producto_id=3),
            _p("Analgésico", "dolor", producto_id=4),
            _p("Vitamina C", "vitamina", producto_id=5),
        ]
        quedan = database.filtrar_por_ficha(productos, ["hongos en la piel"])
        self.assertEqual([p["nombre"] for p in quedan], ["Fungicida"])

    def test_filtrar_ignora_frases_genericas(self):
        productos = [_p("Crema", "piel"), _p("Jarabe", "tos")]
        self.assertEqual(database.filtrar_por_ficha(productos, ["piel", "tos"]), [])

    def test_sinonimos_especificos_conservan_producto(self):
        casos = [
            ("dolor de rodilla", _p("Reum-Stop", "articulaciones")),
            ("gripe", _p("Orégano", "defensas")),
            ("libido", _p("Maca", "deseo sexual")),
        ]
        for necesidad, producto_dict in casos:
            frases = producto._frases_ficha("", necesidad, [], [])
            quedan = database.filtrar_por_ficha([producto_dict], frases)
            self.assertEqual(quedan, [producto_dict], necesidad)


class FallbackFichaModoPruebaTest(unittest.TestCase):
    """KB sin productos: el respaldo por ficha no inventa alternativas."""

    def setUp(self):
        self._modo = patch.object(database, "MODO_PRUEBA", True)
        self._modo.start()
        self.addCleanup(self._modo.stop)
        self._ids = patch.object(database, "PRUEBA_PRODUCTOS_IDS",
                                 [1, 2, 3, 4, 5])
        self._ids.start()
        self.addCleanup(self._ids.stop)

    def _condicion(self, nombre, aliases):
        return {"nombre": nombre, "nombre_norm": database._sin_acentos(nombre),
                "alias_norm": database._sin_acentos(aliases[0]),
                "aliases": [database._sin_acentos(a) for a in aliases]}

    def _ejecutar(self, frase, condiciones, productos):
        datos = {
            "termino": "", "necesidad": frase, "intencion": "producto",
            "requiere_web": False, "busqueda": [], "fallo": False,
            "limite_diario": False,
        }
        with patch.object(producto.comp_kb, "KB_BUSQUEDA", True), \
             patch.object(producto.comp_kb, "buscar_por_kb",
                          new=AsyncMock(return_value=([], condiciones))), \
             patch.object(producto, "extraer_termino", return_value=datos), \
             patch.object(producto, "buscar_producto",
                          new=AsyncMock(return_value=productos)), \
             patch.object(producto, "buscar_por_necesidad",
                          new=AsyncMock(return_value=productos)), \
             patch.object(producto, "generar_respuesta_vendedor",
                          side_effect=AssertionError("no debe llamar al vendedor")), \
             patch.object(producto, "buscar_en_web",
                          side_effect=AssertionError("no debe buscar en web")), \
             patch.object(producto, "TAVILY_API_KEY", ""):
            return asyncio.run(
                producto.ejecutar_busqueda_producto(frase, "", {}))

    def _assert_honesto(self, frase, condiciones, productos):
        respuesta, fase, termino, necesidad, _, _ = self._ejecutar(
            frase, condiciones, productos)
        self.assertEqual(fase, "producto")
        self.assertIn("Por ahora no tenemos un producto para eso", respuesta)
        self.assertIn("asesoría", respuesta)
        self.assertIn("historial", respuesta)
        self.assertEqual(termino, frase)
        self.assertEqual(necesidad, frase)
        for producto_dict in productos:
            self.assertNotIn(producto_dict["nombre"], respuesta)

    def test_hongos_en_la_piel(self):
        self._assert_honesto(
            "tengo hongos en la piel",
            [self._condicion("problemas de piel",
                             ["problemas de piel", "trastornos de la piel"])],
            [_p("Reum-Stop Forte", "dolor e inflamación"),
             _p("Complejo B", "transforman los alimentos en energía")])

    def test_tos_con_flema(self):
        self._assert_honesto(
            "tengo tos con flema",
            [self._condicion("tos", ["tos", "tos seca", "tos húmeda"])],
            [_p("Complejo B", "transforman los alimentos en energía"),
             _p("Traumaliv Plus", "tratamientos para el dolor")])

    def test_caida_del_cabello(self):
        self._assert_honesto(
            "caída del cabello",
            [self._condicion("pérdida de cabello",
                             ["caída del cabello", "perdida del cabello"])],
            [_p("Biotin 500", "cabello fuerte"),
             _p("Collagen Plus", "piel y cabello")])

    def test_varices_en_las_piernas(self):
        self._assert_honesto(
            "várices en las piernas",
            [self._condicion("dolor en las piernas",
                             ["dolor en las piernas"])],
            [_p("Reum-Stop Forte", "dolor"),
             _p("Complejo B", "alimentos")])

    def test_producto_con_frase_completa_si_se_muestra(self):
        datos = {
            "termino": "", "necesidad": "tos con flema",
            "intencion": "producto", "requiere_web": False,
            "busqueda": [], "fallo": False, "limite_diario": False,
        }
        relevante = _p("Jarabe Expectorante", "tos con flema")
        capturado = {}

        def fake_vendedor(mensaje, termino, necesidad, resultados, *args,
                          **kwargs):
            capturado["nombres"] = [p["nombre"] for p in resultados]
            return "respuesta relevante"

        with patch.object(producto.comp_kb, "KB_BUSQUEDA", True), \
             patch.object(producto.comp_kb, "buscar_por_kb",
                          new=AsyncMock(return_value=(
                              [], [self._condicion("tos", ["tos"])]))), \
             patch.object(producto, "extraer_termino", return_value=datos), \
             patch.object(producto, "buscar_producto",
                          new=AsyncMock(return_value=[relevante])), \
             patch.object(producto, "buscar_por_necesidad",
                          new=AsyncMock(return_value=[relevante])), \
             patch.object(producto, "generar_respuesta_vendedor",
                          side_effect=fake_vendedor), \
             patch.object(producto, "TAVILY_API_KEY", ""):
            respuesta, fase, _, _, _, _ = asyncio.run(
                producto.ejecutar_busqueda_producto("tos con flema", "", {}))

        self.assertEqual((respuesta, fase), ("respuesta relevante", "producto"))
        self.assertEqual(capturado["nombres"], ["Jarabe Expectorante"])


if __name__ == "__main__":
    unittest.main()
