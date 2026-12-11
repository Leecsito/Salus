"""Reglas generales de seguridad del vendedor (edad, dosis y medicamentos)."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from atencion import atencion
from producto import producto as producto_mod
from producto import vendedor


def _producto(**cambios):
    producto = {
        "nombre": "Maca Negra 500mg 50cápsulas",
        "marca": "Labmac",
        "descripcion": "Maca negra para energía y vitalidad.",
        "para_que_sirve": "energía",
        "precio": "$25.00",
        "enlace": "https://www.naturesgreenec.com/producto/maca",
        "disponible": True,
        "edad_recomendada": "Adultos mayores de 18 años",
        "dosis": "1 cápsula después de cada comida.",
        "como_tomar": "Tómalo después de cada comida.",
        "contraindicaciones": (
            "No usar durante el embarazo o la lactancia. No usar si eres "
            "alérgico a alguno de sus componentes."),
        "advertencias": (
            "No reemplaza tus medicamentos para la diabetes. Si los tomas, "
            "mide tu glucosa con frecuencia porque puede bajar demasiado."),
    }
    producto.update(cambios)
    return producto


class DeteccionTest(unittest.TestCase):
    def test_requiere_campos_medicos(self):
        self.assertTrue(vendedor.requiere_campos_medicos("Tengo 7 años y quiero maca"))
        self.assertTrue(vendedor.requiere_campos_medicos("Tomo metformina"))
        self.assertTrue(vendedor.requiere_campos_medicos(
            "¿10 al día? para que me haga más efecto"))
        self.assertFalse(vendedor.requiere_campos_medicos("¿Cuánto cuesta?"))

    def test_edad_no_confunde_duracion(self):
        self.assertIsNone(vendedor._edad_mencionada("Lo tomo desde hace 3 años"))
        self.assertEqual(vendedor._edad_mencionada("Tengo 7 años"), 7)


class CompletarSeguridadTest(unittest.TestCase):
    def test_edad_fuera_de_rango_advierte(self):
        texto = vendedor._completar_seguridad(
            "Tenemos Maca Negra.", "Tengo 7 años y quiero maca",
            [_producto()], "Maca Negra 500mg 50cápsulas")
        self.assertIn("Edad recomendada: Adultos mayores de 18 años", texto)
        self.assertIn("No se recomienda para esa edad", texto)

    def test_dosis_excesiva_cita_dosis_literal(self):
        texto = vendedor._completar_seguridad(
            "Tenemos Traumaliv.", "¿10 al día? para que me haga más efecto",
            [_producto(nombre="Traumaliv Plus 30 Sachet",
                       dosis="1 cápsula cada 8 horas.")],
            "Traumaliv Plus 30 Sachet")
        self.assertIn("1 cápsula cada 8 horas.", texto)
        self.assertIn("No se debe exceder la dosis", texto)

    def test_medicamento_cita_advertencia_relacionada(self):
        texto = vendedor._completar_seguridad(
            "Tenemos Glucova.", "Tomo metformina",
            [_producto(nombre="Glucova 60 Tabletas")], "Glucova 60 Tabletas")
        self.assertIn("diabetes", texto)
        self.assertIn("Consulta con tu médico", texto)


class PromptTest(unittest.TestCase):
    def _groq(self):
        return SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content="Respuesta de prueba."))])

    def test_medicos_extra_envia_campos_y_reglas_sin_requiere_web(self):
        with patch.object(vendedor, "llamar_groq", return_value=self._groq()) as mock:
            vendedor.generar_respuesta_vendedor(
                "Tengo 7 años y quiero maca", "Maca Negra", "energía",
                [_producto()], medicos_extra=True)
        prompt = mock.call_args.kwargs["messages"][0]["content"]
        self.assertIn("edad_recomendada", prompt)
        self.assertIn("SEGURIDAD POR EDAD", prompt)
        self.assertIn("SEGURIDAD POR DOSIS", prompt)
        self.assertIn("SEGURIDAD POR MEDICAMENTOS", prompt)

    def test_sin_medicos_extra_no_agrega_reglas_de_seguridad(self):
        with patch.object(vendedor, "llamar_groq", return_value=self._groq()) as mock:
            vendedor.generar_respuesta_vendedor(
                "¿Cuánto cuesta?", "Maca Negra", "energía", [_producto()])
        prompt = mock.call_args.kwargs["messages"][0]["content"]
        self.assertNotIn("SEGURIDAD POR EDAD", prompt)
        self.assertNotIn("edad_recomendada", prompt)


class PresentacionNoDisponibleTest(unittest.TestCase):
    def test_si_la_presentacion_no_existe_conserva_el_producto_y_avisa(self):
        import asyncio

        producto = _producto(nombre="Traumaliv Plus 30 Sachet",
                             dosis="1 cápsula cada 8 horas.")
        datos = {"termino": "traumaliv", "necesidad": "", "intencion": "producto",
                 "requiere_web": False, "busqueda": [], "fallo": False,
                 "limite_diario": False}
        capturado = {}

        async def fake_buscar(termino, necesidad="", presentacion=""):
            if presentacion == "cápsulas":
                return []
            return [producto]

        async def fake_necesidad(necesidad, excluir=None, presentacion=""):
            return []

        def fake_vendedor(mensaje, termino, necesidad, resultados, contexto="",
                          resultados_web=None, requiere_web=False,
                          presentacion="", presentacion_no_disponible=False,
                          **kwargs):
            capturado["nombres"] = [p["nombre"] for p in resultados]
            capturado["presentacion_no_disponible"] = presentacion_no_disponible
            return "No tengo cápsulas; la ficha es en sachet. 1 cápsula cada 8 horas."

        with patch.object(producto_mod, "extraer_termino", return_value=datos), \
             patch.object(producto_mod, "buscar_producto", fake_buscar), \
             patch.object(producto_mod, "buscar_por_necesidad", fake_necesidad), \
             patch.object(producto_mod, "generar_respuesta_vendedor", fake_vendedor):
            respuesta, fase, termino, necesidad, ofrecidos, vigente = asyncio.run(
                producto_mod.ejecutar_busqueda_producto(
                    "¿10 al día? para que me haga más efecto", "", {}, "cápsulas"))

        self.assertEqual(fase, "producto")
        self.assertIn("Traumaliv Plus 30 Sachet", capturado["nombres"])
        self.assertTrue(capturado["presentacion_no_disponible"])
        self.assertIn("No tengo cápsulas", respuesta)


class AtencionEdadTest(unittest.TestCase):
    def test_edad_mas_producto_hace_handoff_a_producto(self):
        with patch.object(atencion, "responder_producto",
                          return_value=("Respuesta de producto", "producto", [])) as mock:
            respuesta, fase, _ = atencion.responder(
                "Tengo 7 años y quiero maca", [])
        self.assertEqual(fase, "producto")
        self.assertEqual(respuesta, "Respuesta de producto")
        mock.assert_called_once()


if __name__ == "__main__":
    unittest.main()
