"""Tests de solo lectura de la repregunta (punto 6)."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from producto import producto


class RepreguntaTest(unittest.TestCase):
    def test_prompt_incluye_necesidad_y_evita_presentacion(self):
        capturado = {}

        def fake_groq(messages, temperature=0.3):
            capturado["prompt"] = messages[0]["content"]
            return SimpleNamespace(choices=[SimpleNamespace(
                message=SimpleNamespace(content="¿Buscas alguna presentación en concreto?"))])

        with patch.object(producto, "llamar_groq", fake_groq):
            texto = producto.generar_repregunta(
                "tienen algo para el estres", "Cliente: hola", "estrés")

        self.assertEqual(texto, "¿Buscas alguna presentación en concreto?")
        self.assertIn('Necesidad ya mencionada: "estrés"', capturado["prompt"])
        self.assertIn("No vuelvas a saludar", capturado["prompt"])
        self.assertIn("NO pidas presentación", capturado["prompt"])

    def test_prompt_sin_necesidad(self):
        capturado = {}

        def fake_groq(messages, temperature=0.3):
            capturado["prompt"] = messages[0]["content"]
            return SimpleNamespace(choices=[SimpleNamespace(
                message=SimpleNamespace(content="¿Qué producto buscas?"))])

        with patch.object(producto, "llamar_groq", fake_groq):
            producto.generar_repregunta("hola", "", "")

        self.assertIn('Necesidad ya mencionada: ""', capturado["prompt"])


if __name__ == "__main__":
    unittest.main()
