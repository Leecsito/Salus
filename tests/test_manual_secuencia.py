"""Secuencia manual simulada: estrés → cómo se toma → gotas → cómo se toma → por qué."""
import unittest
from unittest.mock import AsyncMock, patch

from producto import producto


def _p(nombre, slug, como_tomar="", para="estrés"):
    return {
        "nombre": nombre, "marca": "Marca", "descripcion": para,
        "para_que_sirve": para, "precio": "$10.00",
        "enlace": f"https://www.naturesgreenec.com/producto/{slug}",
        "disponible": True, "como_tomar": como_tomar,
        "dosis": como_tomar,
    }


ASH = _p("Ashwagandha 60 Cápsulas", "ashwagandha-60-capsulas",
         "Tomar 2 cápsulas al día con agua.")
STR = _p("Strestop Gotas 60 ml", "strestop-gotas-60-ml",
         "Tomar 20 gotas al día.")
MUC = _p("Mucolipto Jarabe 120 ml", "mucolipto-jarabe-120-ml")
ANS = _p("Ansiolife 30 ml", "ansiolife-30-ml", "Tomar 20 gotas al día.")


class SecuenciaManualTest(unittest.TestCase):
    def setUp(self):
        self._kb = patch.object(producto.comp_kb, "KB_BUSQUEDA", False)
        self._kb.start()
        self.addCleanup(self._kb.stop)

    def test_secuencia_completa(self):
        llamadas = {"extractor": 0, "vendedor": 0, "mensajes": []}

        def fake_extractor(mensaje, contexto="", producto_vigente="",
                           necesidad_vigente=""):
            llamadas["extractor"] += 1
            plano = producto._normalizar(mensaje)
            if "como se toma" in plano:
                raise AssertionError("una pregunta de dato no debe llamar al extractor")
            if "gotas" in plano:
                return {"termino": "", "necesidad": "estrés",
                        "intencion": "producto", "requiere_web": False,
                        "busqueda": [], "fallo": False, "limite_diario": False}
            if "ashwagandha" in plano:
                return {"termino": "ashwagandha", "necesidad": "estrés",
                        "intencion": "producto", "requiere_web": False,
                        "busqueda": [], "fallo": False, "limite_diario": False}
            return {"termino": "", "necesidad": "estrés",
                    "intencion": "producto", "requiere_web": False,
                    "busqueda": ["ashwagandha", "valeriana"],
                    "fallo": False, "limite_diario": False}

        async def fake_buscar(termino, necesidad="", presentacion=""):
            t = producto._normalizar(termino)
            if "ashwagandha" in t:
                return [] if presentacion == "gotas" else [ASH]
            if "strestop" in t:
                return [STR] if not presentacion or presentacion == "gotas" else []
            if "valeriana" in t:
                return [ASH, MUC]
            if "mucolipto" in t:
                return [MUC]
            return []

        async def fake_necesidad(necesidad, excluir=None, presentacion=""):
            if presentacion == "gotas":
                return [STR]
            return [ASH, STR]

        def fake_vendedor(mensaje, termino, necesidad, resultados, contexto="",
                          resultados_web=None, requiere_web=False,
                          presentacion="", presentacion_no_disponible=False, **kwargs):
            llamadas["vendedor"] += 1
            llamadas["mensajes"].append(mensaje)
            nombre = resultados[0]["nombre"] if resultados else "sin resultados"
            enlace = resultados[0]["enlace"] if resultados else ""
            if "como se toma" in producto._normalizar(mensaje):
                return f"{nombre}: {resultados[0].get('como_tomar', '')}".strip()
            if "porque" in producto._normalizar(mensaje):
                return (
                    f"Porque {nombre} es una opción natural para el estrés. "
                    "Muchas personas la eligen por su perfil suave. "
                    f"Puedes verlo aquí {enlace}."
                )
            return f"Te recomiendo {nombre}. {enlace}".strip()

        with patch.object(producto, "extraer_termino", fake_extractor), \
             patch.object(producto, "buscar_producto", fake_buscar), \
             patch.object(producto, "buscar_por_necesidad", fake_necesidad), \
             patch.object(producto, "menciona_producto", new=AsyncMock(return_value=False)), \
             patch.object(producto, "generar_respuesta_vendedor", fake_vendedor), \
             patch.object(producto, "buscar_en_web", return_value=[]):

            historial = []
            respuesta, fase, historial = producto.responder(
                "tengo estrés", historial)
            self.assertEqual(fase, "producto")
            estado = producto._leer_estado(historial)
            self.assertEqual(estado["producto_actual"]["nombre"], ASH["nombre"])
            self.assertIn(ASH["nombre"], respuesta)

            respuesta, fase, historial = producto.responder(
                "como se toma?", historial)
            estado = producto._leer_estado(historial)
            self.assertEqual(estado["producto_actual"]["nombre"], ASH["nombre"])
            self.assertIn("cápsulas", respuesta)

            respuesta, fase, historial = producto.responder(
                "y en gotas", historial)
            estado = producto._leer_estado(historial)
            self.assertEqual(estado["producto_actual"]["nombre"], STR["nombre"])
            self.assertIn(STR["nombre"], respuesta)

            respuesta, fase, historial = producto.responder(
                "como se toma?", historial)
            estado = producto._leer_estado(historial)
            self.assertEqual(estado["producto_actual"]["nombre"], STR["nombre"])
            self.assertIn("gotas", respuesta)

            respuesta, fase, historial = producto.responder(
                "ashwagandha para el estres? porque?", historial)
            estado = producto._leer_estado(historial)
            self.assertEqual(estado["producto_actual"]["nombre"], ASH["nombre"])
            self.assertIn("Porque", respuesta)
            self.assertIn(ASH["nombre"], respuesta)

        self.assertEqual(llamadas["extractor"], 3)  # turnos 1, 3 y 5
        self.assertEqual(llamadas["vendedor"], 5)   # una por turno, sin regenerar


class ReferenciasRecientesTest(unittest.TestCase):
    def setUp(self):
        self._kb = patch.object(producto.comp_kb, "KB_BUSQUEDA", False)
        self._kb.start()
        self.addCleanup(self._kb.stop)

    def _fakes(self, llamadas):
        def fake_extractor(mensaje, contexto="", producto_vigente="",
                           necesidad_vigente=""):
            plano = producto._normalizar(mensaje)
            if "strestop" in plano:
                termino = "strestop"
            elif "capsulas" in plano:
                termino = "ashwagandha"
            elif "gotero" in plano:
                termino = "Strestop Gotas 60 ml"
            else:
                termino = ""
            return {"termino": termino, "necesidad": "estrés",
                    "intencion": "producto", "requiere_web": False,
                    "busqueda": [], "fallo": False, "limite_diario": False}

        async def fake_buscar(termino, necesidad="", presentacion=""):
            t = producto._normalizar(termino)
            if "strestop" in t:
                return [STR] if not presentacion or presentacion == "gotas" else []
            if "ashwagandha" in t:
                return [ASH] if not presentacion or presentacion == "cápsulas" else []
            if "ansiolife" in t:
                return [ANS]
            return []

        async def fake_necesidad(necesidad, excluir=None, presentacion=""):
            if presentacion == "gotas":
                return [STR, ANS]
            return [ASH, STR]

        def fake_vendedor(mensaje, termino, necesidad, resultados, contexto="",
                          resultados_web=None, requiere_web=False,
                          presentacion="", presentacion_no_disponible=False, **kwargs):
            llamadas["vendedor"].append({
                "mensaje": mensaje,
                "termino": termino,
                "nombres": [p["nombre"] for p in resultados],
                "requiere_web": requiere_web,
                "presentacion": presentacion,
            })
            nombre = resultados[0]["nombre"] if resultados else "sin resultados"
            enlace = resultados[0]["enlace"] if resultados else ""
            if any(p in producto._normalizar(mensaje) for p in (
                    "como se toma", "cada cuanto", "cada cuánto")):
                dato = resultados[0].get("como_tomar", "según ficha") if resultados else ""
                return f"{nombre}: {dato}".strip()
            return f"Te recomiendo {nombre}. {enlace}".strip()

        return fake_extractor, fake_buscar, fake_necesidad, fake_vendedor

    def test_gotero_resuelve_strestop_y_no_mezcla(self):
        llamadas = {"vendedor": [], "web": []}
        fakes = self._fakes(llamadas)
        with patch.object(producto, "extraer_termino", fakes[0]), \
             patch.object(producto, "buscar_producto", fakes[1]), \
             patch.object(producto, "buscar_por_necesidad", fakes[2]), \
             patch.object(producto, "menciona_producto",
                          new=AsyncMock(return_value=False)), \
             patch.object(producto, "generar_respuesta_vendedor", fakes[3]), \
             patch.object(producto, "TAVILY_API_KEY", "test"), \
             patch.object(producto, "buscar_en_web",
                          side_effect=lambda *a, **k: llamadas["web"].append(a) or []):
            historial = []
            respuesta_1, _, historial = producto.responder(
                "quiero strestop en gotas", historial)
            self.assertIn(STR["nombre"], respuesta_1)
            self.assertEqual(producto._leer_estado(historial)["producto_actual"]["nombre"],
                             STR["nombre"])

            respuesta_2, _, historial = producto.responder(
                "y en capsulas?", historial)
            self.assertIn(ASH["nombre"], respuesta_2)
            estado = producto._leer_estado(historial)
            self.assertEqual(estado["producto_actual"]["nombre"], ASH["nombre"])
            self.assertEqual([p["presentacion"] for p in estado["ofrecidos_recientes"]],
                             ["gotas", "cápsulas"])

            respuesta_3, _, historial = producto.responder(
                "y el gotero como se toma?", historial)
            estado = producto._leer_estado(historial)
            self.assertIn(STR["nombre"], respuesta_3)
            self.assertNotIn(ASH["nombre"], respuesta_3)
            self.assertNotIn(ANS["nombre"], respuesta_3)
            self.assertEqual(estado["producto_actual"]["nombre"], STR["nombre"])
            self.assertEqual(llamadas["vendedor"][-1]["nombres"], [STR["nombre"]])
            self.assertTrue(llamadas["vendedor"][-1]["requiere_web"])
            self.assertTrue(llamadas["web"], "debe consultar la web del dato")

            respuesta_4, _, historial = producto.responder(
                "y el de capsulas?", historial)
            estado = producto._leer_estado(historial)
            self.assertIn(ASH["nombre"], respuesta_4)
            self.assertEqual(estado["producto_actual"]["nombre"], ASH["nombre"])
            self.assertEqual(
                [p["presentacion"] for p in estado["ofrecidos_recientes"]],
                ["gotas", "cápsulas"])

    def test_frases_de_frecuencia_cuentan_como_dato(self):
        for frase in ("cada cuánto se debe tomar", "cada cuántas horas",
                      "cuántas veces al día", "cada cuanto", "cuantas veces al dia"):
            self.assertTrue(producto._parece_dato_puntual(frase), frase)

    def test_frecuencia_cuenta_como_dato_y_consulta_web(self):
        llamadas = {"vendedor": [], "web": []}
        fakes = self._fakes(llamadas)
        historial = producto._guardar_estado(
            [], "Strestop Gotas 60 ml", "estrés", [STR["nombre"]],
            producto_actual={"nombre": STR["nombre"], "slug": "strestop-gotas-60-ml"},
            ofrecidos_recientes=[{"nombre": STR["nombre"],
                                  "slug": "strestop-gotas-60-ml",
                                  "presentacion": "gotas"}])
        with patch.object(producto, "extraer_termino",
                          side_effect=AssertionError("dato puntual no debe extraer")), \
             patch.object(producto, "buscar_producto", fakes[1]), \
             patch.object(producto, "buscar_por_necesidad", fakes[2]), \
             patch.object(producto, "menciona_producto",
                          new=AsyncMock(return_value=False)), \
             patch.object(producto, "generar_respuesta_vendedor", fakes[3]), \
             patch.object(producto, "TAVILY_API_KEY", "test"), \
             patch.object(producto, "buscar_en_web",
                          side_effect=lambda *a, **k: llamadas["web"].append(a) or []):
            respuesta, _, historial = producto.responder(
                "cada cuánto se debe tomar?", historial)

        self.assertIn(STR["nombre"], respuesta)
        self.assertNotIn("No tengo información", respuesta)
        self.assertEqual(llamadas["vendedor"][-1]["nombres"], [STR["nombre"]])
        self.assertTrue(llamadas["vendedor"][-1]["requiere_web"])
        self.assertTrue(llamadas["web"], "cada cuánto debe consultar la web")


if __name__ == "__main__":
    unittest.main()
