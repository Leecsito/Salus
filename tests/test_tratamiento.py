"""Tratamiento: enfermedades, productos, filtros, seguridad y transiciones."""
import asyncio
import unittest
from unittest.mock import patch

from flask import Flask, session

import flujo
from historial import historial
from tratamiento import database, seguridad, tratamiento


def _app():
    app = Flask(__name__)
    app.secret_key = "test-tratamiento"
    return app


def _estado_clinico(**overrides):
    datos = {
        "sintomas": [{"id": 4, "nombre": "sensación de quemazón"}],
        "sintomas_texto": "",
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
        "modo": "recopilacion",
        "datos": datos,
        "preguntado": "",
        "completado": True,
    }


def _enfermedad(eid=1, nombre="Afección por H. Pylori", codigo="K29.7"):
    return {
        "id": eid,
        "nombre": nombre,
        "descripcion": "Descripción",
        "codigo_cie10": codigo,
        "puntuacion": 14.0,
        "coincidencias": 4,
        "sintomas": ["sensación de quemazón"],
    }


def _producto(pid=228, nombre="Aloe Flax Elixir", **overrides):
    base = {
        "id": pid,
        "nombre": nombre,
        "marca": "Pronavit",
        "descripcion": "Producto",
        "precio": "$9.50",
        "enlace": f"https://www.naturesgreenec.com/producto/{pid}",
        "para_que_sirve": "",
        "como_tomar": "",
        "dosis_producto": "",
        "via_administracion": "",
        "edad_recomendada": "Mayores de 18 años",
        "contraindicaciones": "Consultar al médico en embarazo o lactancia.",
        "advertencias": "",
        "recomendaciones": "",
        "stock": 10,
        "oculto": 0,
        "disponible": True,
        "dosis": "2 cucharadas",
        "frecuencia": "después de cada comida",
        "duracion_dias": 30,
        "orden": 1,
    }
    base.update(overrides)
    return base


def _tratamiento(tid=293, enfermedad_id=1, productos=None, **overrides):
    base = {
        "id": tid,
        "enfermedad_id": enfermedad_id,
        "nombre": "Protocolo H. Pylori Intensivo",
        "descripcion": "Protocolo",
        "tipo": "curativo",
        "duracion_dias": 30,
        "productos": productos if productos is not None else [_producto()],
    }
    base.update(overrides)
    return base


def _fakes(enfermedades, tratamientos, precauciones):
    async def fake_enfermedades(ids, limite=3):
        return enfermedades

    async def fake_tratamientos(ids):
        return tratamientos

    async def fake_precauciones(ids):
        return precauciones

    return fake_enfermedades, fake_tratamientos, fake_precauciones


class AccesoTest(unittest.TestCase):
    def test_sin_intake_validado_redirige_a_historial(self):
        app = _app()
        estado = _estado_clinico()
        estado["datos"].pop("edad")
        with app.test_request_context("/"):
            session[historial.CLAVE_SESION] = estado
            with patch.object(tratamiento, "buscar_enfermedades",
                              side_effect=AssertionError("no debe consultar")):
                respuesta, fase, historial_conv = tratamiento.responder("ok", [])

        self.assertEqual(fase, "historial")
        self.assertEqual(historial_conv, [])
        self.assertIn("completar tus datos clínicos", respuesta)

    def test_devuelve_historial_conversacional_vacio(self):
        app = _app()
        fakes = _fakes([_enfermedad()], {1: [_tratamiento()]}, {1: ["Precaución"]})
        with app.test_request_context("/"):
            session[historial.CLAVE_SESION] = _estado_clinico()
            with patch.object(tratamiento, "buscar_enfermedades", fakes[0]), \
                 patch.object(tratamiento, "buscar_tratamientos", fakes[1]), \
                 patch.object(tratamiento, "buscar_precauciones", fakes[2]):
                _, fase, historial_conv = tratamiento.responder("ok", [])

        self.assertEqual(fase, "tratamiento")
        self.assertEqual(historial_conv, [])

    def test_primer_turno_no_vende_antes_de_mostrar_el_plan(self):
        app = _app()
        fakes = _fakes([_enfermedad()], {1: [_tratamiento()]}, {1: ["Precaución"]})
        with app.test_request_context("/"):
            session[historial.CLAVE_SESION] = _estado_clinico()
            with patch.object(tratamiento, "buscar_enfermedades", fakes[0]), \
                 patch.object(tratamiento, "buscar_tratamientos", fakes[1]), \
                 patch.object(tratamiento, "buscar_precauciones", fakes[2]):
                respuesta, fase, _ = tratamiento.responder("sí, lo quiero", [])
                self.assertEqual(fase, "tratamiento")
                self.assertIn("Aloe Flax Elixir", respuesta)

                respuesta, fase, historial_conv = tratamiento.responder("sí", [])
                self.assertEqual(fase, "venta")
                self.assertEqual(historial_conv, [])
                self.assertIn("venta", respuesta.lower())


class FlujoTratamientoTest(unittest.TestCase):
    def test_permanecer_en_tratamiento_no_se_bloquea(self):
        app = _app()
        with app.test_request_context("/"):
            session[historial.CLAVE_SESION] = _estado_clinico()
            with patch.dict(flujo.FASES, {
                    "tratamiento": lambda mensaje, hist: ("PLAN", "tratamiento", [])}):
                respuesta, fase, historial_conv = flujo.despachar(
                    "tratamiento", "ok", [])

        self.assertEqual(fase, "tratamiento")
        self.assertEqual(respuesta, "PLAN")
        self.assertEqual(historial_conv, [])


class PresentacionTest(unittest.TestCase):
    def test_muestra_enfermedades_cie10_precauciones_y_aviso(self):
        app = _app()
        enfermedades = [
            _enfermedad(1, "Afección por H. Pylori", "K29.7"),
            _enfermedad(2, "Enfermedad de Crohn", "K50"),
            _enfermedad(3, "Gastritis", "K29.0"),
        ]
        tratamientos = {
            1: [_tratamiento(293, 1)],
            2: [_tratamiento(296, 2, [_producto(300, "Producto Crohn")])],
            3: [_tratamiento(299, 3, [_producto(301, "Producto Gastritis")])],
        }
        precauciones = {
            1: ["Evitar alimentos picantes", "No fumar"],
            2: ["Dieta balanceada"],
            3: ["Hidratarse"],
        }
        fakes = _fakes(enfermedades, tratamientos, precauciones)
        with app.test_request_context("/"):
            session[historial.CLAVE_SESION] = _estado_clinico()
            with patch.object(tratamiento, "buscar_enfermedades", fakes[0]), \
                 patch.object(tratamiento, "buscar_tratamientos", fakes[1]), \
                 patch.object(tratamiento, "buscar_precauciones", fakes[2]):
                respuesta, fase, _ = tratamiento.responder("ok", [])

        self.assertEqual(fase, "tratamiento")
        for texto in ("Afección por H. Pylori", "CIE-10: K29.7",
                      "Enfermedad de Crohn", "CIE-10: K50",
                      "Gastritis", "CIE-10: K29.0",
                      "Evitar alimentos picantes", "No fumar",
                      "no reemplaza"):
            self.assertIn(texto, respuesta)
        self.assertIn("Protocolo H. Pylori Intensivo", respuesta)
        self.assertIn("curativo, 30 días", respuesta)
        self.assertIn("2 cucharadas", respuesta)
        self.assertIn("después de cada comida", respuesta)
        self.assertIn("$9.50", respuesta)
        self.assertIn("https://www.naturesgreenec.com/producto/228", respuesta)

    def test_sin_coincidencias_recomienda_profesional(self):
        app = _app()
        fakes = _fakes([], {}, {})
        with app.test_request_context("/"):
            session[historial.CLAVE_SESION] = _estado_clinico()
            with patch.object(tratamiento, "buscar_enfermedades", fakes[0]), \
                 patch.object(tratamiento, "buscar_tratamientos", fakes[1]), \
                 patch.object(tratamiento, "buscar_precauciones", fakes[2]):
                respuesta, fase, _ = tratamiento.responder("ok", [])

        self.assertEqual(fase, "tratamiento")
        self.assertIn("No encontré una enfermedad compatible", respuesta)
        self.assertIn("profesional de salud", respuesta)
        self.assertIn("no reemplaza", respuesta)

    def test_senales_de_gravedad_no_proponen_productos(self):
        app = _app()
        fakes = _fakes(
            [_enfermedad(33, "Dolor torácico", "R07")],
            {33: [_tratamiento(1, 33, [_producto(9, "Producto Peligroso")])]},
            {33: ["Acudir a urgencias"]},
        )
        async def sin_tratamientos(ids):
            raise AssertionError("no debe consultar productos con señales de gravedad")

        with app.test_request_context("/"):
            session[historial.CLAVE_SESION] = _estado_clinico(
                sintomas=[{"id": 33, "nombre": "dolor en el pecho"}])
            with patch.object(tratamiento, "buscar_enfermedades", fakes[0]), \
                 patch.object(tratamiento, "buscar_tratamientos", sin_tratamientos), \
                 patch.object(tratamiento, "buscar_precauciones", fakes[2]):
                respuesta, fase, _ = tratamiento.responder("ok", [])

        self.assertEqual(fase, "tratamiento")
        self.assertIn("valoración médica urgente", respuesta)
        self.assertIn("No voy a recomendarte productos", respuesta)
        self.assertNotIn("Producto Peligroso", respuesta)
        self.assertIn("Acudir a urgencias", respuesta)


class DisponibilidadTest(unittest.TestCase):
    def test_filtro_desactivado_por_defecto_incluye_sin_stock(self):
        self.assertFalse(tratamiento.FILTRAR_DISPONIBILIDAD)
        app = _app()
        producto = _producto(229, "Producto Agotado", stock=0, disponible=False,
                             oculto=1)
        fakes = _fakes([_enfermedad()], {1: [_tratamiento(productos=[producto])]},
                       {1: ["Precaución"]})
        with app.test_request_context("/"):
            session[historial.CLAVE_SESION] = _estado_clinico()
            with patch.object(tratamiento, "buscar_enfermedades", fakes[0]), \
                 patch.object(tratamiento, "buscar_tratamientos", fakes[1]), \
                 patch.object(tratamiento, "buscar_precauciones", fakes[2]):
                respuesta, _, _ = tratamiento.responder("ok", [])

        self.assertIn("Producto Agotado", respuesta)
        self.assertIn("sin stock", respuesta)

    def test_filtro_activado_elimina_sin_stock_y_ocultos(self):
        app = _app()
        oculto = _producto(230, "Producto Oculto", stock=10, oculto=1)
        agotado = _producto(231, "Producto Agotado", stock=0, disponible=False)
        visible = _producto(232, "Producto Visible", stock=5, oculto=0)
        fakes = _fakes([_enfermedad()],
                       {1: [_tratamiento(productos=[oculto, agotado, visible])]},
                       {1: ["Precaución"]})
        with app.test_request_context("/"):
            session[historial.CLAVE_SESION] = _estado_clinico()
            with patch.object(tratamiento, "buscar_enfermedades", fakes[0]), \
                 patch.object(tratamiento, "buscar_tratamientos", fakes[1]), \
                 patch.object(tratamiento, "buscar_precauciones", fakes[2]), \
                 patch.object(tratamiento, "FILTRAR_DISPONIBILIDAD", True):
                respuesta, _, _ = tratamiento.responder("ok", [])

        self.assertIn("Producto Visible", respuesta)
        self.assertNotIn("Producto Oculto", respuesta)
        self.assertNotIn("Producto Agotado", respuesta)


class SeguridadTest(unittest.TestCase):
    def _datos(self, **overrides):
        datos = {
            "edad": 35,
            "embarazo_lactancia": "no",
            "enfermedades": "ninguna",
            "medicamentos": "ninguno",
            "alergias": "ninguna",
        }
        datos.update(overrides)
        return datos

    def test_edad_fuera_de_rango_descarta(self):
        producto = _producto(edad_recomendada="Mayores de 18 años")
        resultado = seguridad.evaluar_producto(producto, self._datos(edad=15))
        self.assertFalse(resultado["permitido"])
        self.assertIn("mayores de 18", resultado["motivos"][0].lower())

        producto = _producto(edad_recomendada="18+")
        resultado = seguridad.evaluar_producto(producto, self._datos(edad=15))
        self.assertFalse(resultado["permitido"])

    def test_embarazo_con_prohibicion_descarta(self):
        producto = _producto(
            contraindicaciones="No usar durante el embarazo o la lactancia.")
        resultado = seguridad.evaluar_producto(
            producto, self._datos(embarazo_lactancia="sí"))
        self.assertFalse(resultado["permitido"])

    def test_embarazo_con_consulta_solo_advierte(self):
        producto = _producto(
            contraindicaciones="Consultar al médico en embarazo o lactancia.")
        resultado = seguridad.evaluar_producto(
            producto, self._datos(embarazo_lactancia="sí"))
        self.assertTrue(resultado["permitido"])
        self.assertTrue(resultado["advertencias"])

    def test_enfermedad_contraindicada_descarta(self):
        producto = _producto(
            contraindicaciones="No se recomienda para personas con enfermedades hepáticas.")
        resultado = seguridad.evaluar_producto(
            producto, self._datos(enfermedades="hígado graso"))
        self.assertFalse(resultado["permitido"])

    def test_medicamento_con_interaccion_descarta(self):
        producto = _producto(
            contraindicaciones="No usar con anticoagulantes.")
        resultado = seguridad.evaluar_producto(
            producto, self._datos(medicamentos="warfarina"))
        self.assertFalse(resultado["permitido"])

    def test_alergia_especifica_descarta(self):
        producto = _producto(
            advertencias="Personas con alergia a la linaza o al noni.")
        resultado = seguridad.evaluar_producto(
            producto, self._datos(alergias="linaza"))
        self.assertFalse(resultado["permitido"])

    def test_sin_conflictos_permite(self):
        producto = _producto()
        resultado = seguridad.evaluar_producto(producto, self._datos())
        self.assertTrue(resultado["permitido"])
        self.assertEqual(resultado["motivos"], [])

    def test_senales_de_gravedad(self):
        datos = self._datos(
            sintomas=[{"id": 33, "nombre": "dolor en el pecho"}])
        self.assertTrue(seguridad.hay_senales_gravedad(datos))
        self.assertFalse(seguridad.hay_senales_gravedad(
            self._datos(sintomas=[{"id": 4, "nombre": "acidez estomacal"}])))

    def test_producto_descartado_no_se_muestra_en_el_plan(self):
        app = _app()
        peligroso = _producto(240, "Producto Para Adultos",
                              edad_recomendada="Mayores de 18 años")
        seguro = _producto(241, "Producto Familiar", edad_recomendada="Todo público")
        fakes = _fakes([_enfermedad()],
                       {1: [_tratamiento(productos=[peligroso, seguro])]},
                       {1: ["Precaución"]})
        with app.test_request_context("/"):
            session[historial.CLAVE_SESION] = _estado_clinico(edad=15)
            with patch.object(tratamiento, "buscar_enfermedades", fakes[0]), \
                 patch.object(tratamiento, "buscar_tratamientos", fakes[1]), \
                 patch.object(tratamiento, "buscar_precauciones", fakes[2]):
                respuesta, _, _ = tratamiento.responder("ok", [])

        self.assertIn("Producto Familiar", respuesta)
        self.assertNotIn("Producto Para Adultos", respuesta)
        self.assertIn("omití 1 producto", respuesta)


class TransicionesTest(unittest.TestCase):
    def _contexto(self):
        fakes = _fakes([_enfermedad()], {1: [_tratamiento()]}, {1: ["Precaución"]})
        return fakes

    def test_aceptacion_pasa_a_venta(self):
        app = _app()
        fakes = self._contexto()
        with app.test_request_context("/"):
            session[historial.CLAVE_SESION] = _estado_clinico()
            with patch.object(tratamiento, "buscar_enfermedades", fakes[0]), \
                 patch.object(tratamiento, "buscar_tratamientos", fakes[1]), \
                 patch.object(tratamiento, "buscar_precauciones", fakes[2]):
                tratamiento.responder("ok", [])
                respuesta, fase, historial_conv = tratamiento.responder(
                    "quiero comprar", [])

        self.assertEqual(fase, "venta")
        self.assertEqual(historial_conv, [])
        self.assertIn("venta", respuesta.lower())

    def test_continuar_tras_plan_pasa_a_venta(self):
        app = _app()
        fakes = self._contexto()
        with app.test_request_context("/"):
            session[historial.CLAVE_SESION] = _estado_clinico()
            with patch.object(tratamiento, "buscar_enfermedades", fakes[0]), \
                 patch.object(tratamiento, "buscar_tratamientos", fakes[1]), \
                 patch.object(tratamiento, "buscar_precauciones", fakes[2]):
                tratamiento.responder("ok", [])
                respuesta, fase, historial_conv = tratamiento.responder(
                    "continuar", [])

        self.assertEqual(fase, "venta")
        self.assertEqual(historial_conv, [])
        self.assertIn("venta", respuesta.lower())

    def test_pregunta_por_producto_hace_handoff(self):
        app = _app()
        fakes = self._contexto()
        with app.test_request_context("/"):
            session[historial.CLAVE_SESION] = _estado_clinico()
            with patch.object(tratamiento, "buscar_enfermedades", fakes[0]), \
                 patch.object(tratamiento, "buscar_tratamientos", fakes[1]), \
                 patch.object(tratamiento, "buscar_precauciones", fakes[2]), \
                 patch.object(tratamiento, "responder_producto",
                              return_value=("FICHA DEL PRODUCTO", "producto", [])) as mock:
                respuesta, fase, _ = tratamiento.responder(
                    "cuéntame del Aloe Flax Elixir", [])

        self.assertEqual(fase, "producto")
        self.assertEqual(respuesta, "FICHA DEL PRODUCTO")
        self.assertIn("Aloe Flax Elixir", mock.call_args[0][0])

    def test_ordinal_resuelve_el_producto(self):
        app = _app()
        fakes = self._contexto()
        with app.test_request_context("/"):
            session[historial.CLAVE_SESION] = _estado_clinico()
            with patch.object(tratamiento, "buscar_enfermedades", fakes[0]), \
                 patch.object(tratamiento, "buscar_tratamientos", fakes[1]), \
                 patch.object(tratamiento, "buscar_precauciones", fakes[2]), \
                 patch.object(tratamiento, "responder_producto",
                              return_value=("FICHA", "producto", [])) as mock:
                tratamiento.responder("ok", [])
                tratamiento.responder("el primero", [])

        self.assertIn("Aloe Flax Elixir", mock.call_args[0][0])


class DatabaseTest(unittest.TestCase):
    def test_consultas_solo_lectura_y_cie10(self):
        for sql in (database.SQL_ENFERMEDADES, database.SQL_TRATAMIENTOS,
                    database.SQL_PRECAUCIONES):
            self.assertTrue(sql.strip().upper().startswith("SELECT"))
            for prohibida in ("INSERT", "UPDATE", "DELETE", "CREATE", "ALTER", "DROP"):
                self.assertNotIn(prohibida, sql.upper())
        self.assertIn("SUM(s.peso)", database.SQL_ENFERMEDADES)
        self.assertIn("GROUP BY", database.SQL_ENFERMEDADES)
        self.assertIn("ORDER BY puntuacion DESC", database.SQL_ENFERMEDADES)
        self.assertIn("LIMIT ?", database.SQL_ENFERMEDADES)
        self.assertIn("codigo_cie10", database.SQL_ENFERMEDADES)
        self.assertIn("tratamiento_productos", database.SQL_TRATAMIENTOS)
        self.assertIn("COALESCE(tp.orden, 9999)", database.SQL_TRATAMIENTOS)
        self.assertIn("enf_enfermedad_precaucion", database.SQL_PRECAUCIONES)

    def test_sin_sintomas_no_consulta(self):
        with patch.object(database, "_consultar",
                          side_effect=AssertionError("no debe consultar")):
            self.assertEqual(asyncio.run(database.buscar_enfermedades([])), [])

    def test_mapea_tratamientos_productos_y_precauciones(self):
        def fila(t_id=293, e_id=1, t_nombre="Protocolo A", tipo="curativo",
                 dur=30, tp_id=1, dosis="2 cucharadas", frec="al día",
                 tp_dur=30, orden=1, p_id=228, p_nombre="Producto A",
                 precio=9.5, stock=10, oculto=1):
            return (t_id, e_id, t_nombre, "Desc", tipo, dur, tp_id, dosis,
                    frec, tp_dur, orden, p_id, p_nombre, "Marca", "Desc",
                    precio, f"slug-{p_id}", "para", "como", "dosis", "via",
                    "18+", "contra", "adv", "rec", stock, oculto)

        filas_trat = [
            fila(),
            fila(tp_id=2, dosis="1 sobre", frec="al día", orden=2,
                 p_id=229, p_nombre="Producto B", precio=10.0, stock=0, oculto=0),
            fila(t_id=294, t_nombre="Protocolo B", tipo="preventivo", dur=60,
                 tp_id=None, p_id=None),
        ]
        filas_prec = [(1, "Evitar X"), (1, "No fumar")]

        async def fake_consultar(sql, parametros):
            if "enf_enfermedad_precaucion" in sql:
                return filas_prec
            return filas_trat

        async def ejecutar():
            tratamientos = await database.buscar_tratamientos([1])
            precauciones = await database.buscar_precauciones([1])
            return tratamientos, precauciones

        with patch.object(database, "_consultar", fake_consultar):
            tratamientos, precauciones = asyncio.run(ejecutar())

        self.assertEqual(len(tratamientos[1]), 2)
        self.assertEqual([p["nombre"] for p in tratamientos[1][0]["productos"]],
                         ["Producto A", "Producto B"])
        self.assertEqual(tratamientos[1][0]["productos"][0]["dosis"], "2 cucharadas")
        self.assertEqual(tratamientos[1][0]["productos"][0]["orden"], 1)
        self.assertEqual(tratamientos[1][0]["productos"][1]["disponible"], False)
        self.assertEqual(tratamientos[1][1]["productos"], [])
        self.assertEqual(precauciones[1], ["Evitar X", "No fumar"])


if __name__ == "__main__":
    unittest.main()
