"""Casos del plan con extractor y vendedor simulados (punto 7)."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from producto import producto, vendedor


def _p(nombre, para, disponible=True, descripcion=None):
    return {
        "nombre": nombre, "marca": "Marca", "descripcion": descripcion or para,
        "para_que_sirve": para, "precio": "$1.00", "enlace": "https://x",
        "disponible": disponible,
    }


class CasosPlanTest(unittest.TestCase):
    def setUp(self):
        self._kb = patch.object(producto.comp_kb, "KB_BUSQUEDA", False)
        self._kb.start()
        self.addCleanup(self._kb.stop)

    def test_produccion_mucolipto_no_lidera_ni_afirma_beneficios(self):
        llamadas = []

        async def fake_buscar(termino, necesidad="", presentacion=""):
            llamadas.append(termino)
            if termino == "mucolipto":
                return [_p("Mucolipto Jarabe 120 ml", "Acompaña la calma y el equilibrio")]
            if termino == "valeriana":
                return [_p("Valeriana Pasiflora Mejorana 75 ml",
                           "La valeriana se usa tradicionalmente para la relajación y el descanso")]
            if termino == "pasiflora":
                return [_p("Strestop Gotas 60 ml",
                           "coadyuvante en síntomas de estrés, nerviosismo y ansiedad")]
            if termino == "melatonina":
                return [_p("Melatonina 3 mg 60 Tabletas", "facilita la conciliación del sueño")]
            return []

        datos = {
            "termino": "", "necesidad": "estrés", "intencion": "producto",
            "requiere_web": False,
            "busqueda": ["mucolipto", "valeriana", "pasiflora", "melatonina"],
            "fallo": False, "limite_diario": False,
        }

        def fake_groq(messages, temperature=0.3):
            return SimpleNamespace(choices=[SimpleNamespace(
                message=SimpleNamespace(
                    content="Mucolipto Jarabe 120 ml ayuda a recuperar la calma y el equilibrio."))])

        with patch.object(producto, "extraer_termino", return_value=datos), \
             patch.object(producto, "buscar_producto", fake_buscar), \
             patch.object(producto, "buscar_por_necesidad", new=AsyncMock(return_value=[])), \
             patch.object(vendedor, "llamar_groq", fake_groq):
            respuesta, fase, termino, necesidad, ofrecidos, vigente = asyncio.run(
                producto.ejecutar_busqueda_producto("tienen algun producto para el estres", "", {}))

        self.assertEqual(llamadas, ["mucolipto", "valeriana", "pasiflora", "melatonina"])
        self.assertEqual((fase, termino, necesidad), ("producto", "estrés", "estrés"))
        self.assertNotIn("Mucolipto", respuesta)
        self.assertNotIn("calma", respuesta.lower())
        self.assertIn("Strestop Gotas 60 ml", respuesta)
        self.assertIn("Mucolipto Jarabe 120 ml", ofrecidos)

    def test_dormir_prefiere_disponible_en_orden(self):
        resultados = [
            _p("Melatonina + B6", "facilita el sueño", disponible=False),
            _p("Melatonina 3 mg 60 Tabletas", "facilita el sueño", disponible=True),
        ]
        ordenados = producto.ordenar_resultados(resultados, ["melatonina"], "dormir")
        self.assertEqual(ordenados[0]["nombre"], "Melatonina 3 mg 60 Tabletas")


if __name__ == "__main__":
    unittest.main()
