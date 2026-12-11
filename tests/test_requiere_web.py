"""Tests de requiere_web: presentación/precio/stock no lo activan (punto 4)."""
import unittest

from producto import extractor, producto


class RequiereWebTest(unittest.TestCase):
    def test_presentacion_no_activa_requiere_web(self):
        self.assertFalse(producto._parece_dato_puntual("quiero algo en capsulas"))
        self.assertFalse(producto._parece_dato_puntual("y en gotas"))
        self.assertFalse(producto._parece_dato_puntual("mejor en jarabe"))
        self.assertFalse(producto._parece_dato_puntual("¿cuántas cápsulas trae?"))

    def test_precio_y_disponibilidad_no_activan(self):
        self.assertFalse(producto._parece_dato_puntual("¿cuánto cuesta?"))
        self.assertFalse(producto._parece_dato_puntual("¿hay stock?"))

    def test_dato_puntual_de_ficha_si_activa(self):
        self.assertTrue(producto._parece_dato_puntual("¿cómo se toma?"))
        self.assertTrue(producto._parece_dato_puntual("¿tiene contraindicaciones?"))
        self.assertTrue(producto._parece_dato_puntual("¿cuál es la dosis?"))
        self.assertTrue(producto._parece_dato_puntual("¿cuántas al día?"))

    def test_prompt_solo_dosis_contraindicaciones_modo_uso(self):
        linea = next(linea for linea in extractor.PROMPT_EXTRACCION.splitlines()
                     if linea.strip().startswith('- "requiere_web"'))
        self.assertIn("dosis, contraindicaciones o modo de uso", linea)
        self.assertIn("false para presentación/formato", linea)


if __name__ == "__main__":
    unittest.main()
