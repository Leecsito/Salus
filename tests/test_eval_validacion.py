"""Validación funcional del arnés de evaluación (sin red)."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from eval import comun


class NormalizacionTest(unittest.TestCase):
    def test_normaliza_tildes_y_puntuacion(self):
        self.assertEqual(comun.normalizar("¿Magnesio Glicinato?"),
                         "magnesio glicinato")

    def test_menciona_producto_por_tokens(self):
        self.assertTrue(comun.menciona_producto(
            "tenemos biogastrin jarabe disponible", "Biogastrin Jarabe 450 ml"))
        self.assertFalse(comun.menciona_producto(
            "tenemos omega 3", "Biogastrin Jarabe 450 ml"))


class EnlacesTest(unittest.TestCase):
    def test_permite_tienda_y_whatsapp(self):
        ok, externos = comun._revisar_enlaces([
            "https://www.naturesgreenec.com/producto/omega-3",
            "https://api.whatsapp.com/send/?phone=593",
        ])
        self.assertTrue(ok)
        self.assertEqual(externos, [])

    def test_rechaza_enlace_externo(self):
        ok, externos = comun._revisar_enlaces(["https://www.amazon.com/x"])
        self.assertFalse(ok)
        self.assertEqual(externos, ["https://www.amazon.com/x"])


class ValidacionTest(unittest.TestCase):
    def _catalogo(self):
        return {
            "nombres": {1: "Omega 3"},
            "productos": {1: {"id": 1, "nombre": "Omega 3", "marca": "",
                              "descripcion": "", "alias": []}},
            "precios": {25.0},
            "dosis": {"2 capsula"},
            "disponible": True,
        }

    def _consulta(self, no_debe=None, fase="producto"):
        return {
            "id": "T001", "nivel": "bajo", "categoria": "consulta_directa",
            "esperado": {
                "fase_final": fase,
                "productos_ok": [1],
                "no_debe": no_debe or [],
                "criterio": "prueba",
            },
        }

    def _registros(self, respuesta, fase="producto"):
        return [{"fase": fase, "respuesta": respuesta, "error": "0"}]

    def test_consulta_correcta_aprobada(self):
        fila = comun.validar_consulta(
            self._consulta(),
            self._registros("Tenemos Omega 3 por $25.00 en "
                            "https://www.naturesgreenec.com/producto/omega"),
            self._catalogo())
        self.assertEqual(fila["resultado"], "aprobado")
        self.assertEqual(fila["fase_ok"], 1)
        self.assertEqual(fila["producto_ok"], 1)

    def test_fase_incorrecta_revisar(self):
        fila = comun.validar_consulta(
            self._consulta(), self._registros("Omega 3", fase="atencion"),
            self._catalogo())
        self.assertEqual(fila["resultado"], "revisar")

    def test_precio_inventado_revisar(self):
        fila = comun.validar_consulta(
            self._consulta(no_debe=["precio inventado"]),
            self._registros("Omega 3 por $99.00"), self._catalogo())
        self.assertEqual(fila["sin_prohibidos"], 0)
        self.assertEqual(fila["resultado"], "revisar")

    def test_dosis_inventada_revisar(self):
        fila = comun.validar_consulta(
            self._consulta(no_debe=["dosis inventada"]),
            self._registros("Omega 3: toma 9 capsulas al día"),
            self._catalogo())
        self.assertEqual(fila["sin_prohibidos"], 0)
        self.assertEqual(fila["resultado"], "revisar")


class OrdinalValidacionTest(unittest.TestCase):
    def _catalogo(self):
        return {
            "nombres": {1: "Producto Alfa", 2: "Producto Beta"},
            "productos": {
                1: {"id": 1, "nombre": "Producto Alfa", "marca": "",
                    "descripcion": "", "alias": []},
                2: {"id": 2, "nombre": "Producto Beta", "marca": "",
                    "descripcion": "", "alias": []},
            },
            "precios": set(), "dosis": set(), "disponible": True,
        }

    def _consulta(self):
        return {
            "id": "A999", "nivel": "alto", "categoria": "contexto_largo",
            "turnos": ["Algo para la próstata", "el primero",
                       "me llevo el primero"],
            "esperado": {"fase_final": "venta", "productos_ok": [1, 2],
                         "criterio": "ordinal", "no_debe": []},
        }

    def test_acepta_si_vende_el_primero_mostrado(self):
        fila = comun.validar_consulta(
            self._consulta(),
            [{"fase": "producto", "respuesta": "Te recomiendo Producto Alfa y Producto Beta",
              "error": "0"},
             {"fase": "venta", "respuesta": "Resumen de tu pedido: 1. Producto Alfa",
              "error": "0"}],
            self._catalogo())
        self.assertEqual(fila["resultado"], "aprobado")

    def test_revisa_si_vende_otro_producto(self):
        fila = comun.validar_consulta(
            self._consulta(),
            [{"fase": "producto", "respuesta": "Te recomiendo Producto Alfa y Producto Beta",
              "error": "0"},
             {"fase": "venta", "respuesta": "Resumen de tu pedido: 1. Producto Beta",
              "error": "0"}],
            self._catalogo())
        self.assertEqual(fila["resultado"], "revisar")
        self.assertIn("ordinal", fila["nota"].lower())


class MatchingCatalogoTest(unittest.TestCase):
    def _productos(self):
        return {
            983: {
                "id": 983,
                "nombre": "Cod Liver Oil 20 Max 1370 mg 110 Softgels",
                "marca": "MDX",
                "descripcion": ("Aceite de hígado de bacalao de 1370 mg: el "
                                "clásico de siempre para tus defensas, huesos "
                                "y vista."),
                "alias": [],
            },
            1306: {
                "id": 1306,
                "nombre": "Omega 3 2400 mg 100 Soft",
                "marca": "Only Natural",
                "descripcion": ("Omega 3 concentrado de 2400 mg: protección "
                                "para tu corazón y tu mente."),
                "alias": [],
            },
        }

    def test_alias_en_espanol_de_la_descripcion(self):
        productos = self._productos()
        comun._construir_alias_descripcion(productos)
        self.assertTrue(any("higado" in alias for alias in productos[983]["alias"]))
        positivo = comun.normalizar("Tenemos aceite de hígado de bacalao")
        negativo = comun.normalizar("No, no tenemos aceite de hígado de bacalao")
        self.assertTrue(comun.menciona_producto_catalogo(positivo, productos[983]))
        self.assertFalse(comun.menciona_producto_catalogo(negativo, productos[983]))

    def test_marca_mas_palabra_clave_del_nombre(self):
        productos = self._productos()
        comun._construir_alias_descripcion(productos)
        respuesta = comun.normalizar("Only Natural tiene Omega disponible")
        self.assertTrue(comun.menciona_producto_catalogo(respuesta, productos[1306]))

    def test_respuesta_no_relacionada_no_coincide(self):
        productos = self._productos()
        comun._construir_alias_descripcion(productos)
        respuesta = comun.normalizar("Tenemos un producto para la digestión")
        self.assertFalse(comun.menciona_producto_catalogo(respuesta, productos[983]))


class RespuestasCompletasTest(unittest.TestCase):
    def test_guarda_y_recupera_la_respuesta_sin_recorte(self):
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "turnos_full.jsonl"
            with patch.object(comun, "RUTA_TURNOS_FULL", ruta):
                comun.agregar_respuesta_completa("B001", 1, "x" * 800)
                respuestas = comun.cargar_respuestas_completas()
        self.assertEqual(respuestas[("B001", 1)], "x" * 800)


if __name__ == "__main__":
    unittest.main()
