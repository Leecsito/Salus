"""Tests de normalización: mayúscula por oración y nombres de catálogo (punto 5)."""
import unittest

from producto import vendedor


def _p(nombre="Strestop Gotas 60 ml", disponible=True):
    return {
        "nombre": nombre, "marca": "Marca",
        "descripcion": "coadyuvante en síntomas de estrés",
        "para_que_sirve": "coadyuvante en síntomas de estrés",
        "precio": "$9.00", "enlace": "https://x", "disponible": disponible,
    }


class NormalizacionTest(unittest.TestCase):
    def test_capitaliza_cada_oracion_y_respeta_url(self):
        texto = vendedor._capitalizar_oraciones(
            "el producto cuesta $1.00. cuesta poco. puedes verlo aquí. https://x")
        self.assertTrue(texto.startswith("El producto"))
        self.assertIn(". Cuesta poco.", texto)
        self.assertIn(". Puedes verlo aquí. https://x", texto)

    def test_respeta_nombre_exacto_del_catalogo(self):
        texto = vendedor._normalizar_respuesta(
            "el strestop gotas 60 ml cuesta $9.00. cuesta poco.",
            [_p()], "estrés")
        self.assertTrue(texto.startswith("El Strestop Gotas 60 ml"))
        self.assertIn("Cuesta poco.", texto)

    def test_presentacion_sin_stock_antepone_aviso(self):
        texto = vendedor._normalizar_respuesta(
            "el strestop gotas 60 ml cuesta $9.00.",
            [_p()], "estrés", presentacion="crema", presentacion_no_disponible=True)
        self.assertTrue(texto.startswith("No tengo crema para eso con existencias."))

    def test_aviso_presentacion_no_se_duplica(self):
        texto = vendedor._normalizar_respuesta(
            "No tengo crema para eso con existencias. Strestop Gotas 60 ml cuesta $9.00.",
            [_p()], "estrés", presentacion="crema", presentacion_no_disponible=True)
        self.assertEqual(texto.lower().count("no tengo crema para eso con existencias"), 1)


if __name__ == "__main__":
    unittest.main()
