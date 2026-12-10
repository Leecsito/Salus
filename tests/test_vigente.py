"""Tests del producto vigente en __salus_estado__ (seguimientos)."""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from producto import producto

ASHWAGANDHA = "Ashwagandha 60 Cápsulas"
STRESTOP = "Strestop Gotas 60 ml"
ANSIOLIFE = "Ansiolife 30 ml"


def _p(nombre, slug, disponible=True):
    return {
        "nombre": nombre, "marca": "Marca", "descripcion": "estrés",
        "para_que_sirve": "estrés", "precio": "$1.00",
        "enlace": f"https://www.naturesgreenec.com/producto/{slug}",
        "disponible": disponible,
    }


ASH = _p(ASHWAGANDHA, "ashwagandha-60-capsulas-quantumpharm")
STR = _p(STRESTOP, "strestop-gotas-60-ml-phytochemie-392")
ANS = _p(ANSIOLIFE, "ansiolife-30-ml-green-life")


class ProductosMencionadosTest(unittest.TestCase):
    def test_primero_nombrado_y_slug(self):
        texto = "Recomiendo Ashwagandha 60 Cápsulas y también Strestop Gotas 60 ml."
        mencionados = producto._productos_mencionados(texto, [STR, ASH])
        self.assertEqual([p["nombre"] for p in mencionados], [ASHWAGANDHA, STRESTOP])

        solo_slug = "Ver https://www.naturesgreenec.com/producto/strestop-gotas-60-ml-phytochemie-392"
        mencionados = producto._productos_mencionados(solo_slug, [ASH, STR])
        self.assertEqual([p["nombre"] for p in mencionados], [STRESTOP])

    def test_nombre_con_espacio_especial(self):
        ash_especial = _p("Ashwagandha 60\u202fCápsulas",
                          "ashwagandha-60-capsulas-quantumpharm")
        texto = "Recomiendo Ashwagandha 60 Cápsulas y también Strestop Gotas 60 ml."
        mencionados = producto._productos_mencionados(texto, [ash_especial, STR])
        self.assertEqual([p["nombre"] for p in mencionados],
                         ["Ashwagandha 60\u202fCápsulas", STRESTOP])


class FlujoVigenteTest(unittest.TestCase):
    def setUp(self):
        self._kb = patch.object(producto.comp_kb, "KB_BUSQUEDA", False)
        self._kb.start()
        self.addCleanup(self._kb.stop)

    def test_estres_como_se_toma_gotas_como_se_toma(self):
        llamadas = {"extractor": [], "buscar": [], "necesidad": [], "vendedor": []}

        def fake_extractor(mensaje, contexto="", producto_vigente="", necesidad_vigente=""):
            plano = producto._normalizar(mensaje)
            llamadas["extractor"].append((mensaje, producto_vigente, necesidad_vigente))
            if "como se toma" in plano:
                raise AssertionError("un seguimiento de dato no debe llamar al extractor")
            if "gotas" in plano:
                return {"termino": "mucolipto", "necesidad": "estrés",
                        "intencion": "producto", "requiere_web": False,
                        "busqueda": [], "fallo": False, "limite_diario": False}
            return {"termino": "", "necesidad": "estrés", "intencion": "producto",
                    "requiere_web": False,
                    "busqueda": ["ashwagandha", "strestop"],
                    "fallo": False, "limite_diario": False}

        async def fake_buscar(termino, necesidad="", presentacion=""):
            llamadas["buscar"].append((termino, presentacion))
            if "ashwagandha" in termino.lower():
                return [] if presentacion == "gotas" else [ASH, STR]
            if "strestop" in termino.lower():
                return [STR] if presentacion == "gotas" else [STR, ANS]
            return [ASH, STR]

        async def fake_necesidad(necesidad, excluir=None, presentacion=""):
            llamadas["necesidad"].append((necesidad, presentacion, list(excluir or [])))
            return [STR, ANS] if presentacion == "gotas" else [ASH, STR]

        def fake_vendedor(mensaje, termino, necesidad, resultados, contexto="",
                          resultados_web=None, requiere_web=False,
                          presentacion="", presentacion_no_disponible=False, **kwargs):
            llamadas["vendedor"].append({
                "termino": termino,
                "presentacion": presentacion,
                "nombres": [p["nombre"] for p in resultados],
            })
            if len(resultados) > 1 and "tienen algo" in producto._normalizar(mensaje):
                return f"Recomiendo {resultados[0]['nombre']} y también {resultados[1]['nombre']}."
            primero = resultados[0]["nombre"] if resultados else "sin resultados"
            return f"Para {primero}: información del producto."

        with patch.object(producto, "extraer_termino", fake_extractor), \
             patch.object(producto, "buscar_producto", fake_buscar), \
             patch.object(producto, "buscar_por_necesidad", fake_necesidad), \
             patch.object(producto, "menciona_producto", new=AsyncMock(return_value=False)), \
             patch.object(producto, "generar_respuesta_vendedor", fake_vendedor), \
             patch.object(producto, "buscar_en_web", return_value=[]):
            historial = []
            _, _, historial = producto.responder("tienen algo para el estres", historial)
            estado = producto._leer_estado(historial)
            self.assertEqual(estado["ultimo_ofrecido"], ASHWAGANDHA)

            respuesta, _, historial = producto.responder("como se toma?", historial)
            estado = producto._leer_estado(historial)
            self.assertEqual(estado["ultimo_ofrecido"], ASHWAGANDHA)
            self.assertEqual(llamadas["vendedor"][-1]["termino"], ASHWAGANDHA)
            self.assertEqual(llamadas["vendedor"][-1]["nombres"], [ASHWAGANDHA])
            self.assertIn(ASHWAGANDHA, respuesta)

            respuesta, _, historial = producto.responder("y en gotas", historial)
            estado = producto._leer_estado(historial)
            self.assertEqual(estado["ultimo_ofrecido"], STRESTOP)
            self.assertEqual(llamadas["vendedor"][-1]["presentacion"], "gotas")
            self.assertIn(STRESTOP, respuesta)

            respuesta, _, historial = producto.responder("como se toma?", historial)
            estado = producto._leer_estado(historial)
            self.assertEqual(estado["ultimo_ofrecido"], STRESTOP)
            self.assertEqual(llamadas["vendedor"][-1]["termino"], STRESTOP)
            self.assertEqual(llamadas["vendedor"][-1]["nombres"], [STRESTOP])
            self.assertIn(STRESTOP, respuesta)

        self.assertEqual(len(llamadas["extractor"]), 2)  # turno 1 y turno "y en gotas"

    def test_consulta_web_sin_necesidad_repetida(self):
        consulta = producto.consulta_web(
            "Strestop Gotas 60 ml", "estrés", "como se toma?", incluir_necesidad=False)
        self.assertEqual(consulta, "Strestop Gotas 60 ml como se toma?")
        self.assertNotIn("estrés", consulta)


if __name__ == "__main__":
    unittest.main()
