"""Tests de solo lectura de seguimientos y alternativas (punto 2)."""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from producto import database, producto


def _p(nombre, disponible=True):
    return {
        "nombre": nombre, "marca": "Marca", "descripcion": "descripcion",
        "para_que_sirve": "estrés", "precio": "$1.00", "enlace": None,
        "disponible": disponible,
    }


class AlternativaTest(unittest.TestCase):
    def test_pide_alternativa(self):
        self.assertTrue(producto._pide_alternativa("no tienen otro producto para el estres??"))
        self.assertTrue(producto._pide_alternativa("y alguno mas barato"))
        self.assertTrue(producto._pide_alternativa("otra opcion?"))
        self.assertFalse(producto._pide_alternativa("¿cómo se toma?"))
        self.assertFalse(producto._pide_alternativa("¿cuál me recomiendas?"))

    def test_estado_guarda_ofrecidos(self):
        historial = producto._guardar_estado([], "mucolipto", "estrés",
                                             ["Mucolipto", "Strestop", "Mucolipto"])
        estado = producto._leer_estado(historial)
        self.assertEqual(estado["ofrecidos"], ["Mucolipto", "Strestop"])

    def test_estado_antiguo_sin_ofrecidos(self):
        historial = [{"role": "system",
                      "content": '__salus_estado__{"termino": "mucolipto", "necesidad": "estrés"}'}]
        self.assertEqual(producto._leer_estado(historial)["ofrecidos"], [])

    def test_responder_publico_guarda_ofrecidos(self):
        with patch.object(producto, "ejecutar_busqueda_producto",
                          new=AsyncMock(return_value=("respuesta", "producto",
                                                      "mucolipto", "estrés", ["Mucolipto"],
                                                      "Mucolipto"))):
            respuesta, fase, historial = producto.responder("hola", [])

        estado = producto._leer_estado(historial)
        self.assertEqual((respuesta, fase), ("respuesta", "producto"))
        self.assertEqual(estado["ofrecidos"], ["Mucolipto"])
        self.assertEqual(estado["ultimo_ofrecido"], "Mucolipto")

    def test_alternativa_excluye_ofrecidos_y_no_llama_extractor(self):
        llamadas = {}

        async def fake_buscar_necesidad(necesidad, excluir=None, presentacion=""):
            llamadas["necesidad"] = necesidad
            llamadas["excluir"] = list(excluir or [])
            return [_p("Strestop Gotas"), _p("Ansiolife")]

        def fake_vendedor(mensaje, termino, necesidad, resultados, contexto="",
                          resultados_web=None, requiere_web=False, **kwargs):
            llamadas["termino_vendedor"] = termino
            llamadas["nombres"] = [p["nombre"] for p in resultados]
            return "alternativas mock"

        estado = {"termino": "mucolipto", "necesidad": "estrés",
                  "ofrecidos": ["Mucolipto Jarabe 120 ml"]}
        with patch.object(producto, "extraer_termino",
                          side_effect=AssertionError("no debe llamar al extractor")), \
             patch.object(producto, "menciona_producto", new=AsyncMock(return_value=False)), \
             patch.object(producto, "buscar_por_necesidad", fake_buscar_necesidad), \
             patch.object(producto, "generar_respuesta_vendedor", fake_vendedor):
            respuesta, fase, termino, necesidad, ofrecidos, vigente = asyncio.run(
                producto.ejecutar_busqueda_producto(
                    "no tienen otro producto para el estres??", "", estado))

        self.assertEqual(llamadas["necesidad"], "estrés")
        self.assertEqual(llamadas["excluir"], ["Mucolipto Jarabe 120 ml"])
        self.assertEqual(llamadas["termino_vendedor"], "estrés")
        self.assertEqual(llamadas["nombres"], ["Strestop Gotas", "Ansiolife"])
        self.assertEqual((respuesta, fase, termino), ("alternativas mock", "producto", "mucolipto"))
        self.assertIn("Strestop Gotas", ofrecidos)
        self.assertIn("Ansiolife", ofrecidos)
        self.assertIn("Mucolipto Jarabe 120 ml", ofrecidos)

    def test_sin_alternativas_responde_sin_inventar(self):
        estado = {"termino": "mucolipto", "necesidad": "estrés",
                  "ofrecidos": ["Mucolipto Jarabe 120 ml"]}
        with patch.object(producto, "menciona_producto", new=AsyncMock(return_value=False)), \
             patch.object(producto, "buscar_por_necesidad", new=AsyncMock(return_value=[])), \
             patch.object(producto, "extraer_termino",
                          side_effect=AssertionError("no debe llamar al extractor")):
            respuesta, fase, termino, necesidad, ofrecidos, vigente = asyncio.run(
                producto.ejecutar_busqueda_producto(
                    "no tienen otro producto para el estres??", "", estado))

        self.assertIn("No encontré más opciones", respuesta)
        self.assertEqual((fase, termino), ("producto", "mucolipto"))
        self.assertEqual(ofrecidos, ["Mucolipto Jarabe 120 ml"])


class BuscarPorNecesidadTest(unittest.TestCase):
    def test_sql_y_exclusion(self):
        capturado = {}

        async def fake_consultar(sql, parametros):
            capturado["sql"] = sql
            capturado["parametros"] = parametros
            return [_p("Mucolipto"), _p("Strestop Gotas")]

        with patch.object(database, "_consultar", fake_consultar):
            filas = asyncio.run(database.buscar_por_necesidad(
                "estres", excluir=["Mucolipto"]))

        self.assertIn("para_que_sirve", capturado["sql"])
        self.assertIn("descripcion", capturado["sql"])
        self.assertEqual([p["nombre"] for p in filas], ["Strestop Gotas"])


if __name__ == "__main__":
    unittest.main()
