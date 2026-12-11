"""Estado compacto de sesión, producto vigente y tamaño de cookie."""
import asyncio
import json
import random
import string
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from flask import Flask

from atencion import atencion
from atencion.atencion import PROMPT_SISTEMA_RECEPCION
from asesoria import asesoria
from core.sesion import compactar_historial
from producto import producto


def _p(nombre, slug):
    return {
        "nombre": nombre,
        "marca": "Marca",
        "descripcion": "estrés",
        "para_que_sirve": "estrés",
        "precio": "$1.00",
        "enlace": f"https://www.naturesgreenec.com/producto/{slug}",
        "disponible": True,
    }


class CompactacionTest(unittest.TestCase):
    def test_quita_prompt_y_json_y_conserva_estado(self):
        historial = [
            {"role": "system", "content": PROMPT_SISTEMA_RECEPCION},
            {"role": "user", "content": "quiero algo para el estrés"},
            {"role": "assistant", "content": json.dumps(
                {"respuesta": "Claro, revisemos opciones.", "intencion": "producto"})},
        ]
        historial = producto._guardar_estado(
            historial, "estrés", "estrés", ["Producto A"],
            producto_actual={"nombre": "Producto A", "slug": "producto-a"})
        compacto = compactar_historial(historial)

        self.assertFalse(any(
            m.get("role") == "system" and "recepcionista" in (m.get("content") or "")
            for m in compacto))
        self.assertFalse(any(
            '"intencion"' in (m.get("content") or "") for m in compacto))
        self.assertEqual([m["role"] for m in compacto], ["user", "assistant", "system"])
        estado = producto._leer_estado(compacto)
        self.assertEqual(estado["producto_actual"],
                         {"nombre": "Producto A", "slug": "producto-a"})
        self.assertEqual(estado["ultimo_ofrecido"], "Producto A")

    def test_cookie_menor_3kb_tras_10_turnos(self):
        app = Flask(__name__)
        app.secret_key = "test"
        serializador = app.session_interface.get_signing_serializer(app)
        historial = [{"role": "system", "content": PROMPT_SISTEMA_RECEPCION}]
        rng = random.Random(42)
        alfabeto = string.ascii_letters + string.digits + "     "
        for i in range(10):
            # Texto poco comprimible: mide el peor caso práctico.
            variado = "".join(rng.choice(alfabeto) for _ in range(350))
            historial.append({"role": "user", "content": f"mensaje {i} {variado}"})
            historial.append({"role": "assistant", "content": (
                f"respuesta {i} {variado} " +
                f"https://www.naturesgreenec.com/producto/producto-{i}")})
            historial = producto._guardar_estado(
                historial, f"producto {i}", "estrés", [f"Producto {i}"],
                presentacion="gotas",
                producto_actual={"nombre": f"Producto {i}", "slug": f"producto-{i}"})

        compacto = compactar_historial(historial)
        cookie = serializador.dumps({"fase": "producto", "historial": compacto})
        self.assertLess(len(cookie), 3000)
        self.assertLessEqual(len([m for m in compacto if m["role"] != "system"]), 8)


class HandoffTest(unittest.TestCase):
    def test_atencion_pasa_solo_texto_sin_prompt_ni_json(self):
        respuesta = SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content=json.dumps(
                {"respuesta": "Claro, dame un momento.", "intencion": "producto"})))])
        estado = [{"role": "system", "content": "__salus_estado__{}"}]
        with patch.object(atencion, "llamar_groq", return_value=respuesta), \
             patch.object(atencion, "responder_producto",
                          return_value=("Producto listo", "producto", estado)) as mock:
            _, fase, historial = atencion.responder(
                "quiero ashwagandha", [])

        historial_pasado = mock.call_args[0][1]
        self.assertEqual(fase, "producto")
        self.assertEqual(historial, estado)
        self.assertFalse(any(m.get("role") == "system" for m in historial_pasado))
        self.assertFalse(any('"intencion"' in m.get("content", "")
                             for m in historial_pasado))
        self.assertEqual(historial_pasado[-1],
                         {"role": "user", "content": "quiero ashwagandha"})

    def test_asesoria_pasa_solo_texto_y_conserva_estado(self):
        respuesta = SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content=json.dumps({
                "respuesta": "Te recomiendo valeriana.",
                "estado": "producto_encontrado",
                "producto_sugerido": "valeriana",
            })))])
        estado = [{"role": "system", "content": "__salus_estado__{}"}]
        with patch.object(asesoria, "llamar_groq", return_value=respuesta), \
             patch.object(asesoria, "responder_producto",
                          return_value=("Producto listo", "producto", estado)) as mock:
            respuesta_final, fase, historial = asesoria.responder(
                "tengo estrés", [])

        historial_pasado = mock.call_args[0][1]
        self.assertEqual(fase, "producto")
        self.assertEqual(historial, estado)
        self.assertIn("Producto listo", respuesta_final)
        self.assertFalse(any(m.get("role") == "system" for m in historial_pasado))
        self.assertFalse(any('"estado"' in m.get("content", "")
                             for m in historial_pasado))


class ProductoActualTest(unittest.TestCase):
    def test_estado_guarda_producto_actual_sin_termino(self):
        historial = producto._guardar_estado(
            [], "Ashwagandha", "estrés", ["Ashwagandha 60 Cápsulas"],
            producto_actual={"nombre": "Ashwagandha 60 Cápsulas",
                             "slug": "ashwagandha-60-capsulas"})
        estado = producto._leer_estado(historial)
        self.assertEqual(estado["producto_actual"]["slug"],
                         "ashwagandha-60-capsulas")
        self.assertNotIn('"termino"', historial[-1]["content"])

    def test_responder_guarda_ninguno_si_no_hay_producto(self):
        with patch.object(
                producto, "ejecutar_busqueda_producto",
                new=AsyncMock(return_value=("No encontré.", "producto", "", "", [], None))):
            _, fase, historial = producto.responder("mensaje", [])
        estado = producto._leer_estado(historial)
        self.assertEqual(fase, "producto")
        self.assertIsNone(estado["producto_actual"])

    def test_enlace_del_vendedor_manda_sobre_primera_mencion(self):
        mucolipto = _p("Mucolipto Jarabe 120 ml", "mucolipto-jarabe-120-ml")
        strestop = _p("Strestop Gotas 60 ml", "strestop-gotas-60-ml")
        texto = (
            "Mucolipto Jarabe 120 ml es para la tos. "
            "Para el estrés te recomiendo Strestop Gotas 60 ml "
            "https://www.naturesgreenec.com/producto/strestop-gotas-60-ml"
        )
        elegido = producto._producto_elegido(
            texto, [mucolipto, strestop], "Mucolipto Jarabe 120 ml", es_dato=False)
        self.assertEqual(elegido["nombre"], "Strestop Gotas 60 ml")

    def test_pregunta_de_dato_sigue_al_producto_respondido(self):
        mucolipto = _p("Mucolipto Jarabe 120 ml", "mucolipto-jarabe-120-ml")
        strestop = _p("Strestop Gotas 60 ml", "strestop-gotas-60-ml")
        texto = "Strestop Gotas 60 ml: Tomar 20 gotas al día."
        elegido = producto._producto_elegido(
            texto, [mucolipto, strestop], "Mucolipto Jarabe 120 ml", es_dato=True)
        self.assertEqual(elegido["nombre"], "Strestop Gotas 60 ml")


if __name__ == "__main__":
    unittest.main()
