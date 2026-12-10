"""Validación funcional del arnés de evaluación (sin red)."""
import unittest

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


if __name__ == "__main__":
    unittest.main()
