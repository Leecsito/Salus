"""Precios: todo precio mostrado debe venir del catálogo, no del LLM."""
import unittest
from unittest.mock import patch

from core.precios import corregir_precios
from producto import vendedor


def _producto(nombre="Vitaminas K2+d3 90 Cápsulas", precio="$45.00"):
    return {
        "nombre": nombre, "marca": "Green Life", "descripcion": "huesos",
        "para_que_sirve": "huesos", "precio": precio,
        "enlace": "https://www.naturesgreenec.com/producto/x",
        "disponible": True,
    }


class PreciosTest(unittest.TestCase):
    def test_reemplaza_precio_inventado(self):
        producto = _producto()
        for texto in ("Cuesta $25.99.", "Cuesta 29,90 €.", "Precio: $99.00"):
            corregido = corregir_precios(texto, [producto], [producto])
            self.assertIn("$45.00", corregido)
            self.assertNotIn("25.99", corregido)
            self.assertNotIn("29,90", corregido)
            self.assertNotIn("99.00", corregido)

    def test_conserva_precio_real(self):
        producto = _producto()
        self.assertIn("$45.00", corregir_precios("Cuesta $45.00", [producto],
                                                 [producto]))

    def test_sin_producto_elimina_precio(self):
        self.assertNotIn("$", corregir_precios("Cuesta $25.99", [], []))

    def test_vendedor_corrige_respuesta_del_llm(self):
        producto = _producto()
        with patch.object(vendedor, "llamar_groq") as mock:
            mock.return_value.choices = [type("C", (), {
                "message": type("M", (), {"content": "Cuesta 29,90 €."})})()]
            texto = vendedor.generar_respuesta_vendedor(
                "¿cuánto cuesta el complejo de vitaminas K2 y D3?",
                "vitaminas k2 d3", "", [producto], "", [], False)
        self.assertIn("$45.00", texto)
        self.assertNotIn("29,90", texto)


if __name__ == "__main__":
    unittest.main()
