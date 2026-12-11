"""Tests de small talk: sin volver a saludar y retomando el tema (punto 7)."""
import asyncio
import unittest
from unittest.mock import patch

from producto import producto


class SmallTalkTest(unittest.TestCase):
    def test_detecta_saludos_y_como_estas(self):
        self.assertTrue(producto._es_small_talk("holaaaa"))
        self.assertTrue(producto._es_small_talk("como estas?"))
        self.assertTrue(producto._es_small_talk("buenas tardes"))
        self.assertFalse(producto._es_small_talk("hola, quiero algo para el estrés"))

    def test_responde_sin_hola_y_retoma_tema(self):
        estado = {"termino": "estrés", "necesidad": "estrés",
                  "ofrecidos": ["Strestop Gotas 60 ml"],
                  "presentacion": "gotas", "ultimo_ofrecido": "Strestop Gotas 60 ml"}
        with patch.object(producto, "extraer_termino",
                          side_effect=AssertionError("small talk no debe llamar al extractor")), \
             patch.object(producto, "buscar_producto",
                          side_effect=AssertionError("small talk no debe consultar Turso")):
            respuesta, fase, termino, necesidad, ofrecidos, vigente = asyncio.run(
                producto.ejecutar_busqueda_producto("como estas?", "contexto previo", estado))

        self.assertEqual((fase, termino, necesidad), ("producto", "estrés", "estrés"))
        self.assertIn("estrés", respuesta)
        self.assertNotIn("¡hola", respuesta.lower())
        self.assertFalse(respuesta.lower().startswith("hola"))
        self.assertIn("Strestop Gotas 60 ml", ofrecidos)

    def test_holaaaa_con_contexto_sin_estado(self):
        with patch.object(producto, "extraer_termino",
                          side_effect=AssertionError("small talk no debe llamar al extractor")):
            respuesta, fase, termino, necesidad, ofrecidos, vigente = asyncio.run(
                producto.ejecutar_busqueda_producto("holaaaa", "Cliente: hola", {}))

        self.assertEqual(fase, "producto")
        self.assertNotIn("¡hola", respuesta.lower())
        self.assertIn("Todo bien", respuesta)


if __name__ == "__main__":
    unittest.main()
