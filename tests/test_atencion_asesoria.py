"""Atención y asesoría: no recomiendan antes de consultar el catálogo."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from asesoria import asesoria
from atencion import atencion


def _respuesta(texto):
    return SimpleNamespace(choices=[SimpleNamespace(
        message=SimpleNamespace(content=texto))])


PRODUCTO = ("Strestop Gotas 60 ml. Tomar 20 gotas al día.", "producto", [])


class AtencionTest(unittest.TestCase):
    def setUp(self):
        self._kb = patch.object(atencion.comp_kb, "KB_BUSQUEDA", False)
        self._kb.start()
        self.addCleanup(self._kb.stop)

    def test_necesidad_concreta_va_directo_a_producto_sin_llm(self):
        with patch.object(atencion, "llamar_groq",
                          side_effect=AssertionError("no debe llamar a atención")), \
             patch.object(atencion, "responder_producto",
                          return_value=PRODUCTO) as producto:
            respuesta, fase, _ = atencion.responder(
                "que tienen para el estres?", [])

        self.assertEqual(fase, "producto")
        self.assertEqual(respuesta, PRODUCTO[0])
        self.assertEqual(producto.call_count, 1)
        for prohibido in ("té", "infusión", "revisaré el stock", "cápsula"):
            self.assertNotIn(prohibido, respuesta.lower())

    def test_me_siento_mal_pregunta_sin_consultar_producto(self):
        with patch.object(atencion, "llamar_groq", return_value=_respuesta(json.dumps({
                "respuesta": "¿Qué síntomas tienes?",
                "intencion": "asesoria",
             }))), \
             patch.object(atencion, "responder_producto",
                          side_effect=AssertionError("no debe consultar producto")):
            respuesta, fase, _ = atencion.responder("me siento mal", [])

        self.assertEqual(fase, "asesoria")
        self.assertIn("¿Qué síntomas", respuesta)

    def test_handoff_producto_no_concatena_texto_de_atencion(self):
        with patch.object(atencion, "llamar_groq", return_value=_respuesta(json.dumps({
                "respuesta": "Claro, te sugiero un té de valeriana.",
                "intencion": "producto",
             }))), \
             patch.object(atencion, "responder_producto",
                          return_value=PRODUCTO):
            respuesta, fase, _ = atencion.responder("busco valeriana", [])

        self.assertEqual(fase, "producto")
        self.assertEqual(respuesta, PRODUCTO[0])
        self.assertNotIn("té", respuesta.lower())
        self.assertNotIn("revisaré", respuesta.lower())


class AsesoriaTest(unittest.TestCase):
    def test_solo_estres_va_directo_a_producto_sin_llm(self):
        with patch.object(asesoria, "llamar_groq",
                          side_effect=AssertionError("no debe preguntar síntomas")), \
             patch.object(asesoria, "responder_producto",
                          return_value=PRODUCTO) as producto:
            respuesta, fase, _ = asesoria.responder("solo estres", [])

        self.assertEqual(fase, "producto")
        self.assertEqual(respuesta, PRODUCTO[0])
        self.assertEqual(producto.call_count, 1)

    def test_me_siento_mal_pregunta_sintomas(self):
        with patch.object(asesoria, "llamar_groq", return_value=_respuesta(json.dumps({
                "respuesta": "¿Qué síntomas tienes?",
                "estado": "consultando",
                "producto_sugerido": "",
             }))), \
             patch.object(asesoria, "responder_producto",
                          side_effect=AssertionError("no debe consultar producto")):
            respuesta, fase, _ = asesoria.responder("me siento mal", [])

        self.assertEqual(fase, "asesoria")
        self.assertIn("¿Qué síntomas", respuesta)

    def test_producto_encontrado_devuelve_solo_catalogo(self):
        with patch.object(asesoria, "llamar_groq", return_value=_respuesta(json.dumps({
                "respuesta": "Te recomiendo una cápsula de valeriana. Revisaré el stock.",
                "estado": "producto_encontrado",
                "producto_sugerido": "valeriana",
             }))), \
             patch.object(asesoria, "responder_producto",
                          return_value=PRODUCTO):
            respuesta, fase, _ = asesoria.responder("me siento mal", [])

        self.assertEqual(fase, "producto")
        self.assertEqual(respuesta, PRODUCTO[0])
        self.assertNotIn("cápsula", respuesta.lower())
        self.assertNotIn("revisaré", respuesta.lower())


if __name__ == "__main__":
    unittest.main()
