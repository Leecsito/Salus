"""Tests de presentación: detección, filtro y fallback (puntos 1 y 2)."""
import asyncio
import unittest
from unittest.mock import patch

from producto import database, producto


def _p(nombre, para="estrés", disponible=True):
    return {
        "nombre": nombre, "marca": "Marca", "descripcion": para,
        "para_que_sirve": para, "precio": "$1.00", "enlace": "https://x",
        "disponible": disponible,
    }


class DeteccionPresentacionTest(unittest.TestCase):
    def test_detecta_presentaciones(self):
        self.assertEqual(producto.detectar_presentacion("quiero algo en capsulas"), "cápsulas")
        self.assertEqual(producto.detectar_presentacion("y en gotas"), "gotas")
        self.assertEqual(producto.detectar_presentacion("mejor en jarabe"), "jarabe")
        self.assertEqual(producto.detectar_presentacion("en tabletas"), "tabletas")
        self.assertEqual(producto.detectar_presentacion("no tienen en esa presentacion?"), "")
        self.assertTrue(producto._menciona_presentacion_previa(
            "no tienen en esa presentacion?"))

    def test_filtro_sql_por_nombre(self):
        filtro, parametros = database._filtro_presentacion("cápsulas")
        self.assertIn("nombre_producto", filtro)
        self.assertEqual(parametros, ["%capsula%", "%capsulas%", "%caps%"])
        filtro_gotas, parametros_gotas = database._filtro_presentacion("gotas")
        self.assertIn("nombre_producto", filtro_gotas)
        self.assertEqual(parametros_gotas, ["%gota%", "%gotas%", "%gotero%",
                                            "%gota%", "%gotero%", "%pipeta%"])


class FlujoPresentacionTest(unittest.TestCase):
    def _ejecutar(self, mensaje, presentacion):
        llamadas = {}
        mucolipto = _p("Mucolipto Jarabe 120 ml", "Acompaña la calma y el equilibrio")
        ashwagandha = _p("Ashwagandha 60 Cápsulas", "estrés")
        strestop = _p("Strestop Gotas 60 ml", "estrés")

        async def fake_buscar(termino, necesidad="", presentacion=""):
            llamadas.setdefault("buscar", []).append((termino, presentacion))
            if termino == "mucolipto" and presentacion:
                return []
            if termino == "mucolipto":
                return [mucolipto]
            return []

        async def fake_necesidad(necesidad, excluir=None, presentacion=""):
            llamadas.setdefault("necesidad", []).append((necesidad, presentacion, list(excluir or [])))
            if presentacion == "cápsulas":
                return [ashwagandha]
            if presentacion == "crema":
                return []
            return [strestop]

        def fake_vendedor(mensaje, termino, necesidad, resultados, contexto="",
                          resultados_web=None, requiere_web=False,
                          presentacion="", presentacion_no_disponible=False, **kwargs):
            llamadas["vendedor"] = {
                "termino": termino, "resultados": [p["nombre"] for p in resultados],
                "presentacion": presentacion,
                "presentacion_no_disponible": presentacion_no_disponible,
                "requiere_web": requiere_web,
            }
            nombre = resultados[0]["nombre"] if resultados else "sin resultados"
            return f"Recomiendo {nombre}."

        datos = {
            "termino": "mucolipto", "necesidad": "estrés", "intencion": "producto",
            "requiere_web": True, "busqueda": [], "fallo": False, "limite_diario": False,
        }
        estado = {"termino": "estrés", "necesidad": "estrés",
                  "ofrecidos": ["Strestop Gotas 60 ml"],
                  "presentacion": "gotas", "ultimo_ofrecido": "Strestop Gotas 60 ml"}

        with patch.object(producto, "extraer_termino", return_value=datos), \
             patch.object(producto, "buscar_producto", fake_buscar), \
             patch.object(producto, "buscar_por_necesidad", fake_necesidad), \
             patch.object(producto, "generar_respuesta_vendedor", fake_vendedor):
            respuesta, fase, termino, necesidad, ofrecidos, vigente = asyncio.run(
                producto.ejecutar_busqueda_producto(mensaje, "contexto", estado, presentacion))

        return respuesta, fase, termino, necesidad, ofrecidos, vigente, llamadas

    def test_capsulas_descarta_mucolipto_y_busca_por_necesidad(self):
        respuesta, fase, termino, necesidad, ofrecidos, vigente, llamadas = self._ejecutar(
            "quiero algo en capsulas, no tienen en esa presentacion?", "cápsulas")

        self.assertEqual((fase, termino, necesidad), ("producto", "estrés", "estrés"))
        self.assertIn("Ashwagandha 60 Cápsulas", respuesta)
        self.assertNotIn("Mucolipto", respuesta)
        self.assertEqual(llamadas["vendedor"]["presentacion"], "cápsulas")
        self.assertFalse(llamadas["vendedor"]["presentacion_no_disponible"])
        self.assertFalse(llamadas["vendedor"]["requiere_web"])
        self.assertTrue(any(p == "cápsulas" for _, p in llamadas["buscar"]))
        self.assertTrue(any(p == "cápsulas" for _, p, _ in llamadas["necesidad"]))

    def test_presentacion_sin_stock_ofrece_alternativa(self):
        respuesta, fase, termino, necesidad, ofrecidos, vigente, llamadas = self._ejecutar(
            "quiero algo en crema", "crema")

        self.assertIn("Strestop Gotas 60 ml", respuesta)
        self.assertTrue(llamadas["vendedor"]["presentacion_no_disponible"])
        self.assertEqual(llamadas["vendedor"]["presentacion"], "crema")


if __name__ == "__main__":
    unittest.main()
