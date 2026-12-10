"""Historial clínico: intake, reconocimiento de síntomas, modos y guardas."""
import random
import string
import unittest
from unittest.mock import patch

from flask import Flask, session

import flujo
from historial import historial, sintomas


def _app():
    app = Flask(__name__)
    app.secret_key = "test-historial"
    return app


def _reconocer(texto):
    """Reconocedor simulado: evita Turso y distingue el texto de entrada."""
    plano = texto.lower()
    if "cabeza" in plano:
        return [{"id": 42, "nombre": "dolor de cabeza", "peso": 3.0}]
    if "nausea" in plano or "náusea" in plano:
        return [{"id": 28, "nombre": "náuseas", "peso": 4.0}]
    return []


def _estado_completo(**overrides):
    datos = {
        "sintomas": [{"id": 42, "nombre": "dolor de cabeza"}],
        "sintomas_texto": "me duele la cabeza",
        "desde_cuando": "hace 3 días",
        "edad": 35,
        "embarazo_lactancia": "no",
        "enfermedades": "ninguna",
        "medicamentos": "ninguno",
        "alergias": "ninguna",
    }
    datos.update(overrides)
    return {
        "v": historial.VERSION_ESTADO,
        "modo": "consulta",
        "datos": datos,
        "preguntado": "",
        "completado": True,
    }


class IntakeTest(unittest.TestCase):
    def test_pregunta_uno_por_uno_y_transiciona(self):
        app = _app()
        with app.test_request_context("/"), \
             patch.object(historial, "reconocer_sintomas", side_effect=_reconocer):

            respuesta, fase, historial_conv = historial.responder(
                "quiero un tratamiento", [])
            self.assertIn("síntomas", respuesta.lower())
            self.assertEqual(fase, "historial")
            self.assertEqual(historial_conv, [])
            self.assertEqual(session[historial.CLAVE_SESION]["datos"], {})

            respuesta, fase, historial_conv = historial.responder(
                "me duele la cabeza", [])
            self.assertIn("desde cuándo", respuesta.lower())
            self.assertEqual(fase, "historial")
            self.assertEqual(historial_conv, [])
            datos = session[historial.CLAVE_SESION]["datos"]
            self.assertEqual(datos["sintomas"][0]["nombre"], "dolor de cabeza")
            # Al reconocer el síntoma no se duplica el mensaje completo.
            self.assertNotIn("sintomas_texto", datos)

            respuesta, fase, historial_conv = historial.responder(
                "hace 3 días", [])
            self.assertIn("años", respuesta.lower())
            self.assertEqual((fase, historial_conv), ("historial", []))
            self.assertEqual(session[historial.CLAVE_SESION]["datos"]["desde_cuando"],
                             "hace 3 días")

            respuesta, fase, historial_conv = historial.responder("35 años", [])
            self.assertIn("embarazada", respuesta.lower())
            self.assertEqual(session[historial.CLAVE_SESION]["datos"]["edad"], 35)

            respuesta, fase, historial_conv = historial.responder("no", [])
            self.assertIn("enfermedad", respuesta.lower())
            self.assertEqual(
                session[historial.CLAVE_SESION]["datos"]["embarazo_lactancia"], "no")

            respuesta, fase, historial_conv = historial.responder("ninguna", [])
            self.assertIn("medicamento", respuesta.lower())
            self.assertEqual(
                session[historial.CLAVE_SESION]["datos"]["enfermedades"], "ninguna")

            # Medicamentos es mínimo: "no sé" no avanza, se vuelve a preguntar.
            respuesta, fase, historial_conv = historial.responder("no sé", [])
            self.assertIn("medicamento", respuesta.lower())
            self.assertEqual(fase, "historial")
            self.assertNotIn("medicamentos",
                             session[historial.CLAVE_SESION]["datos"])

            respuesta, fase, historial_conv = historial.responder("ninguno", [])
            self.assertIn("alergias", respuesta.lower())
            self.assertEqual(
                session[historial.CLAVE_SESION]["datos"]["medicamentos"], "ninguno")
            self.assertTrue(historial.intake_validado())

            respuesta, fase, historial_conv = historial.responder(
                "alergia a la penicilina", [])
            self.assertEqual(fase, "tratamiento")
            self.assertEqual(historial_conv, [])
            self.assertIn("datos mínimos", respuesta.lower())
            self.assertEqual(
                session[historial.CLAVE_SESION]["datos"]["alergias"],
                "alergia a la penicilina")

    def test_minimos_incompletos_repite_la_pregunta(self):
        app = _app()
        with app.test_request_context("/"), \
             patch.object(historial, "reconocer_sintomas", side_effect=_reconocer):
            historial.responder("tengo dolor de cabeza", [])
            historial.responder("hace 2 días", [])
            # Una frase de avance no se guarda como respuesta clínica.
            respuesta, fase, _ = historial.responder("listo", [])
            self.assertIn("años", respuesta.lower())
            self.assertEqual(fase, "historial")
            self.assertNotIn("edad", session[historial.CLAVE_SESION]["datos"])

            # Edad inválida: se repite la pregunta y no se guarda.
            respuesta, fase, _ = historial.responder("no sé", [])
            self.assertIn("años", respuesta.lower())
            self.assertEqual(fase, "historial")
            self.assertNotIn("edad", session[historial.CLAVE_SESION]["datos"])

            historial.responder("40", [])
            historial.responder("no aplica", [])
            historial.responder("ninguna", [])
            # "sí" no da el detalle de medicamentos: se vuelve a preguntar.
            respuesta, fase, _ = historial.responder("sí", [])
            self.assertIn("medicamento", respuesta.lower())
            self.assertNotIn("medicamentos", session[historial.CLAVE_SESION]["datos"])
            self.assertFalse(historial.intake_validado())
            # Sin medicamentos no hay intake válido.
            respuesta, fase, _ = historial.responder("no sé", [])
            self.assertIn("medicamento", respuesta.lower())
            self.assertEqual(fase, "historial")
            self.assertFalse(historial.intake_validado())

    def test_sin_historial_conversacional_con_datos_de_salud(self):
        app = _app()
        with app.test_request_context("/"), \
             patch.object(historial, "reconocer_sintomas", side_effect=_reconocer):
            for mensaje in ("quiero un tratamiento", "me duele la cabeza",
                            "hace 3 días", "35 años", "no", "ninguna"):
                _, _, historial_conv = historial.responder(mensaje, [])
                self.assertEqual(historial_conv, [])

            # Los datos clínicos viven en su propia clave, no en "historial".
            self.assertIn(historial.CLAVE_SESION, session)
            self.assertNotIn("historial", session)


class ModosTest(unittest.TestCase):
    def test_consulta_muestra_el_historial_de_la_sesion(self):
        app = _app()
        with app.test_request_context("/"):
            session[historial.CLAVE_SESION] = _estado_completo()
            respuesta, fase, historial_conv = historial.responder(
                "muéstrame mi historial", [])

        self.assertEqual(fase, "historial")
        self.assertEqual(historial_conv, [])
        self.assertIn("dolor de cabeza", respuesta)
        self.assertIn("35 años", respuesta)
        self.assertIn("ninguno", respuesta)
        self.assertIn("no se guardan en la base de datos", respuesta)

    def test_consulta_completa_pasa_a_tratamiento_si_lo_pide(self):
        app = _app()
        with app.test_request_context("/"):
            session[historial.CLAVE_SESION] = _estado_completo()
            respuesta, fase, historial_conv = historial.responder(
                "quiero un tratamiento", [])

        self.assertEqual(fase, "tratamiento")
        self.assertEqual(historial_conv, [])
        self.assertIn("datos mínimos", respuesta.lower())

    def test_consulta_sin_datos_inicia_el_intake(self):
        app = _app()
        with app.test_request_context("/"):
            respuesta, fase, historial_conv = historial.responder(
                "quiero ver mi historial", [])

            self.assertEqual(fase, "historial")
            self.assertEqual(historial_conv, [])
            self.assertIn("todavía no tengo datos", respuesta.lower())
            self.assertIn("síntomas", respuesta.lower())
            estado = session[historial.CLAVE_SESION]
            self.assertEqual(estado["modo"], "recopilacion")

    def test_cookie_con_historial_clinico_menor_4kb(self):
        app = _app()
        serializador = app.session_interface.get_signing_serializer(app)
        rng = random.Random(42)

        def aleatorio(n):
            return "".join(rng.choice(string.ascii_letters + string.digits + " ")
                           for _ in range(n))

        estado = _estado_completo(
            sintomas=[{"id": i, "nombre": aleatorio(90)} for i in range(8)],
            sintomas_texto=aleatorio(240),
            desde_cuando=aleatorio(240),
            enfermedades=aleatorio(240),
            medicamentos=aleatorio(240),
            alergias=aleatorio(240),
        )
        cookie = serializador.dumps({
            "fase": "historial",
            "historial": [],
            historial.CLAVE_SESION: estado,
            "_v": 4,
        })
        self.assertLess(len(cookie), 4000)


class ExtraccionTest(unittest.TestCase):
    def test_edad_y_duracion_no_se_confunden(self):
        self.assertEqual(historial._extraer_edad("tengo 35 años"), 35)
        self.assertIsNone(historial._extraer_edad("hace 35 años"))
        self.assertEqual(historial._extraer_desde("hace 35 años"), "hace 35 años")
        self.assertEqual(historial._extraer_desde("el año pasado"), "el año pasado")


class SintomasTest(unittest.TestCase):
    FILAS = [
        (42, "dolor de cabeza", 3.0, "dolor de cabeza"),
        (42, "dolor de cabeza", 3.0, "cefalea"),
        # Dato cruzado real de la tabla: no debe ganarle al nombre exacto.
        (23, "fiebre", 3.0, "dolor de cabeza"),
        (28, "náuseas", 4.0, "nauseas"),
        (143, "insomnio", 5.0, "dificultad para dormir"),
    ]

    def test_reconoce_por_nombre_sin_falso_positivo_cruzado(self):
        with patch.object(sintomas, "_filas", return_value=self.FILAS):
            encontrados = sintomas.reconocer_sintomas(
                "tengo dolor de cabeza y náuseas")
        nombres = [s["nombre"] for s in encontrados]
        self.assertIn("dolor de cabeza", nombres)
        self.assertIn("náuseas", nombres)
        self.assertNotIn("fiebre", nombres)

    def test_reconoce_frase_coloquial_contra_la_tabla(self):
        with patch.object(sintomas, "_filas", return_value=self.FILAS):
            encontrados = sintomas.reconocer_sintomas("no puedo dormir")
            self.assertEqual([s["nombre"] for s in encontrados], ["insomnio"])
            encontrados = sintomas.reconocer_sintomas("no concilio el sueño")
            self.assertEqual([s["nombre"] for s in encontrados], ["insomnio"])

    def test_fallback_por_palabra_en_el_nombre(self):
        with patch.object(sintomas, "_filas", return_value=self.FILAS):
            encontrados = sintomas.reconocer_sintomas("la cabeza me molesta")
        self.assertEqual(encontrados[0]["nombre"], "dolor de cabeza")

    def test_sin_filas_no_falla(self):
        with patch.object(sintomas, "_filas", return_value=[]):
            self.assertEqual(sintomas.reconocer_sintomas("me duele la cabeza"), [])

    def test_consulta_solo_lectura(self):
        sql = sintomas.SQL_SINTOMAS.upper()
        self.assertTrue(sql.strip().startswith("SELECT"))
        for prohibida in ("INSERT", "UPDATE", "DELETE", "CREATE", "ALTER", "DROP"):
            self.assertNotIn(prohibida, sql)


class GuardaFlujoTest(unittest.TestCase):
    def test_bloquea_tratamiento_con_intake_incompleto(self):
        app = _app()
        with app.test_request_context("/"):
            session[historial.CLAVE_SESION] = _estado_completo(
                medicamentos="", completado=False)
            with patch.dict(flujo.FASES, {
                    "historial": lambda mensaje, hist: ("Listo", "tratamiento", [])}):
                respuesta, fase, historial_conv = flujo.despachar(
                    "historial", "listo", [])

        self.assertEqual(fase, "historial")
        self.assertEqual(historial_conv, [])
        self.assertEqual(respuesta, flujo.TRANSICION_INTAKE_INCOMPLETO)

    def test_permite_tratamiento_con_intake_validado(self):
        app = _app()
        with app.test_request_context("/"):
            session[historial.CLAVE_SESION] = _estado_completo()
            with patch.dict(flujo.FASES, {
                    "historial": lambda mensaje, hist: ("Listo", "tratamiento", []),
                    "tratamiento": lambda mensaje, hist: ("PLAN", "tratamiento", [])}):
                respuesta, fase, historial_conv = flujo.despachar(
                    "historial", "listo", [])

        self.assertEqual(fase, "tratamiento")
        self.assertEqual(respuesta, "PLAN")

    def test_handoff_presenta_el_plan_en_el_mismo_turno(self):
        app = _app()
        with app.test_request_context("/"):
            session[historial.CLAVE_SESION] = _estado_completo()
            with patch.dict(flujo.FASES, {
                    "historial": lambda mensaje, hist: ("Listo", "tratamiento", []),
                    "tratamiento": lambda mensaje, hist: ("PLAN", "tratamiento", [])}):
                respuesta, fase, historial_conv = flujo.despachar(
                    "historial", "listo", [])

        self.assertEqual(fase, "tratamiento")
        self.assertEqual(respuesta, "PLAN")
        self.assertEqual(historial_conv, [])


if __name__ == "__main__":
    unittest.main()
