"""Venta: precios/promos, carrito, checkout, WhatsApp y transiciones."""
import asyncio
import unittest
from datetime import datetime
from unittest.mock import patch
from urllib.parse import parse_qs, unquote, urlparse

from flask import Flask, session

import flujo
from historial import historial
from producto import producto as comp_producto
from tratamiento import tratamiento as comp_tratamiento
from venta import database, precios, venta as comp_venta
from venta.preparacion import consumir_seed, marcar_agregando, preparar_venta
from venta.whatsapp import construir_mensaje, construir_url


def _app():
    app = Flask(__name__)
    app.secret_key = "test-venta"
    return app


def _producto(pid=228, nombre="Aloe Flax Elixir", precio1=9.5, cantidad=1,
              stock=10, oculto=1, tipo_promo=None, valor_promo=None):
    return {
        "id": pid,
        "nombre": nombre,
        "precio1": precio1,
        "slug": f"slug-{pid}",
        "stock": stock,
        "oculto": oculto,
        "disponible": stock > 0,
        "tipo_promo": tipo_promo,
        "valor_promo": valor_promo,
        "descripcion_promo": "",
        "cantidad": cantidad,
    }


def _fake_cargar(productos):
    async def fake(items):
        return [dict(p) for p in productos]
    return fake


def _estado_clinico():
    return {
        "v": historial.VERSION_ESTADO,
        "modo": "recopilacion",
        "datos": {
            "sintomas": [{"id": 4, "nombre": "sensación de quemazón"}],
            "edad": 35,
            "embarazo_lactancia": "no",
            "enfermedades": "ninguna",
            "medicamentos": "ninguno",
            "alergias": "ninguna",
        },
        "preguntado": "",
        "completado": True,
    }


def _tratamiento_para_venta():
    producto = {
        "id": 228, "nombre": "Aloe Flax Elixir", "marca": "Pronavit",
        "precio": "$9.50", "enlace": "https://x/228", "disponible": True,
        "stock": 10, "oculto": 1, "edad_recomendada": "Mayores de 18 años",
        "contraindicaciones": "", "advertencias": "",
        "dosis": "2 cucharadas", "frecuencia": "al día", "duracion_dias": 30,
        "orden": 1,
    }
    return {
        "id": 1, "enfermedad_id": 1, "nombre": "Protocolo", "tipo": "curativo",
        "duracion_dias": 30, "productos": [producto],
    }


class PreciosTest(unittest.TestCase):
    def test_sin_promo(self):
        r = precios.calcular_item(10, 2)
        self.assertEqual((r["precio_unitario"], r["subtotal"]), (10.0, 20.0))
        self.assertIsNone(r["tipo_promo"])

    def test_2x1_clasico_sin_valor(self):
        r = precios.calcular_item(10, 2, "2x1", None)
        self.assertEqual((r["precio_unitario"], r["subtotal"]), (10.0, 10.0))
        self.assertIn("2x1", r["promo"])
        r = precios.calcular_item(10, 3, "2x1", 0)
        self.assertEqual(r["subtotal"], 20.0)

    def test_2x1_con_valor_de_par(self):
        r = precios.calcular_item(10, 2, "2x1", 15)
        self.assertEqual((r["precio_unitario"], r["subtotal"]), (10.0, 15.0))
        r = precios.calcular_item(10, 3, "2x1", 15)
        self.assertEqual(r["subtotal"], 25.0)
        self.assertIn("$15.00", r["promo"])

    def test_descuento_pct(self):
        r = precios.calcular_item(10, 2, "descuento_pct", 10)
        self.assertEqual((r["precio_unitario"], r["subtotal"]), (9.0, 18.0))
        self.assertEqual(r["promo"], "-10%")
        r = precios.calcular_item(10, 1, "descuento_pct", 150)
        self.assertEqual(r["precio_unitario"], 0.0)

    def test_descuento_fijo(self):
        r = precios.calcular_item(10, 2, "descuento_fijo", 2)
        self.assertEqual((r["precio_unitario"], r["subtotal"]), (8.0, 16.0))
        self.assertEqual(r["promo"], "-$2.00")

    def test_precio_especial(self):
        r = precios.calcular_item(10, 2, "precio_especial", 7)
        self.assertEqual((r["precio_unitario"], r["subtotal"]), (7.0, 14.0))
        self.assertIn("precio especial", r["promo"])

    def test_promos_invalidas_usan_precio_original(self):
        for tipo, valor in (
                ("descuento_pct", None),
                ("descuento_fijo", None),
                ("descuento_fijo", -1),
                ("precio_especial", 0),
                ("tipo_desconocido", 5)):
            r = precios.calcular_item(10, 2, tipo, valor)
            self.assertEqual(r["precio_unitario"], 10.0, (tipo, valor))
            self.assertEqual(r["subtotal"], 20.0, (tipo, valor))

        # En 2x1, un valor no numérico se interpreta como 2x1 clásico
        # (misma regla que `precioPar2x1` en la tienda).
        r = precios.calcular_item(10, 2, "2x1", "no-es-numero")
        self.assertEqual((r["precio_unitario"], r["subtotal"]), (10.0, 10.0))

    def test_redondeo_a_centavos(self):
        r = precios.calcular_item(9.99, 3, "descuento_pct", 12.5)
        self.assertEqual(r["precio_unitario"], 8.74)
        self.assertEqual(r["subtotal"], 26.22)


class CarritoTest(unittest.TestCase):
    def test_resumen_desde_semilla(self):
        app = _app()
        producto = _producto(precio1=10.0, cantidad=2, tipo_promo="2x1",
                             valor_promo=15)
        with app.test_request_context("/"):
            preparar_venta([{"producto_id": 228, "cantidad": 2}], modo="nuevo")
            with patch.object(comp_venta, "cargar_productos", _fake_cargar([producto])):
                respuesta, fase, historial_conv = comp_venta.responder("", [])

        self.assertEqual(fase, "venta")
        self.assertEqual(historial_conv, [])
        self.assertIn("Resumen de tu pedido", respuesta)
        self.assertIn("cantidad: 2", respuesta)
        self.assertIn("unitario: $10.00", respuesta)
        self.assertIn("subtotal: $15.00", respuesta)
        self.assertIn("Total: $15.00", respuesta)
        self.assertIn("continuar", respuesta.lower())

    def test_cambia_cantidad_y_quita_producto(self):
        app = _app()
        producto = _producto()
        with app.test_request_context("/"):
            preparar_venta([{"producto_id": 228, "cantidad": 1}], modo="nuevo")
            with patch.object(comp_venta, "cargar_productos", _fake_cargar([producto])):
                comp_venta.responder("", [])
                respuesta, fase, _ = comp_venta.responder("quita el 9", [])
                self.assertEqual(fase, "venta")
                self.assertIn("cuál producto", respuesta.lower())

                respuesta, fase, _ = comp_venta.responder("pon 3 en el 1", [])
                self.assertEqual(fase, "venta")
                self.assertIn("cantidad: 3", respuesta)
                self.assertIn("Total: $28.50", respuesta)

                respuesta, fase, _ = comp_venta.responder("quita el 1", [])
                self.assertEqual(fase, "venta")
                self.assertIn("vacío", respuesta.lower())
                self.assertTrue(session.get("venta_agregando"))

                respuesta, fase, _ = comp_venta.responder("cancelar", [])
                self.assertEqual(fase, "atencion")
                self.assertIn("cancelado", respuesta.lower())

    def test_pregunta_comparativa_no_quita_item(self):
        app = _app()
        producto = _producto()
        with app.test_request_context("/"):
            preparar_venta([{"producto_id": 228, "cantidad": 1}], modo="nuevo")
            with patch.object(comp_venta, "cargar_productos", _fake_cargar([producto])):
                comp_venta.responder("", [])
                respuesta, fase, _ = comp_venta.responder(
                    "¿cuál tiene menos contraindicaciones?", [])
                estado = comp_venta._leer_estado()
        self.assertEqual(fase, "venta")
        self.assertEqual(len(estado["items"]), 1)
        self.assertIn("Resumen", respuesta)

    def test_cancelar_sin_carrito_vuelve_atencion(self):
        app = _app()
        with app.test_request_context("/"):
            respuesta, fase, _ = comp_venta.responder("anula", [])
        self.assertEqual(fase, "atencion")
        self.assertIn("cancelado", respuesta.lower())

    def test_agrega_cantidad_por_nombre(self):
        app = _app()
        productos = [
            _producto(228, "Aloe Flax Elixir"),
            _producto(229, "Biogastrin Jarabe", precio1=10.0),
        ]
        with app.test_request_context("/"):
            preparar_venta([{"producto_id": 228, "cantidad": 1},
                            {"producto_id": 229, "cantidad": 1}], modo="nuevo")
            with patch.object(comp_venta, "cargar_productos", _fake_cargar(productos)):
                comp_venta.responder("", [])
                respuesta, fase, _ = comp_venta.responder(
                    "agrega 1 de Biogastrin", [])
                self.assertEqual(fase, "venta")
                self.assertIn("Biogastrin Jarabe — cantidad: 2", respuesta)

    def test_sin_pedido_redirige_a_producto(self):
        app = _app()
        with app.test_request_context("/"):
            respuesta, fase, _ = comp_venta.responder("hola", [])
            self.assertEqual(fase, "producto")
            self.assertIn("No tengo un pedido en curso", respuesta)
            self.assertTrue(session.get("venta_agregando"))

    def test_agregar_otro_producto_hace_handoff(self):
        app = _app()
        producto = _producto()
        with app.test_request_context("/"):
            preparar_venta([{"producto_id": 228, "cantidad": 1}], modo="nuevo")
            with patch.object(comp_venta, "cargar_productos", _fake_cargar([producto])), \
                 patch.object(comp_venta, "responder_producto",
                              return_value=("Dime cuál", "producto", [])):
                comp_venta.responder("", [])
                respuesta, fase, _ = comp_venta.responder(
                    "agregar otro producto", [])
                self.assertEqual(fase, "producto")
                self.assertEqual(respuesta, "Dime cuál")
                self.assertTrue(session.get("venta_agregando"))
                self.assertIsNotNone(session.get("venta_actual"))

    def test_cancelar_vuelve_a_atencion(self):
        app = _app()
        producto = _producto()
        with app.test_request_context("/"):
            preparar_venta([{"producto_id": 228, "cantidad": 1}], modo="nuevo")
            with patch.object(comp_venta, "cargar_productos", _fake_cargar([producto])):
                comp_venta.responder("", [])
                respuesta, fase, _ = comp_venta.responder("cancelar", [])
                self.assertEqual(fase, "atencion")
                self.assertIn("cancelado", respuesta.lower())
                self.assertIsNone(session.get("venta_actual"))


class CheckoutTest(unittest.TestCase):
    def _confirmacion(self):
        return {"factura_id": "NG2026010100001", "cliente_id": 7, "pin": "4321"}

    def test_nombre_telefono_confirmacion_y_whatsapp(self):
        app = _app()
        producto = _producto(cantidad=1)
        with app.test_request_context("/"):
            preparar_venta([{"producto_id": 228, "cantidad": 1}], modo="nuevo")
            with patch.object(comp_venta, "cargar_productos", _fake_cargar([producto])), \
                 patch.object(comp_venta, "_generar_pin", return_value="4321"), \
                 patch.object(comp_venta, "confirmar_pedido",
                              return_value=self._confirmacion()) as mock:
                comp_venta.responder("", [])
                r, f, _ = comp_venta.responder("continuar", [])
                self.assertIn("nombre completo", r.lower())
                self.assertNotIn("Resumen de tu pedido", r)
                r, f, _ = comp_venta.responder("Ana Pérez", [])
                self.assertIn("teléfono", r.lower())
                self.assertNotIn("Resumen de tu pedido", r)
                r, f, _ = comp_venta.responder("0999999999", [])
                self.assertIn("¿Confirmas el pedido?", r)
                self.assertNotIn("Resumen de tu pedido", r)
                respuesta, fase, historial_conv = comp_venta.responder("sí", [])

        self.assertEqual(fase, "atencion")
        self.assertEqual(historial_conv, [])
        self.assertIn("NG2026010100001", respuesta)
        self.assertIn("4321", respuesta)
        self.assertIn("https://api.whatsapp.com/send/?phone=593963379526", respuesta)
        args = mock.call_args.args
        self.assertEqual(args[4], "4321")
        self.assertEqual(args[1], 9.5)
        self.assertEqual(args[2], 0.0)
        self.assertEqual(args[3], 9.5)
        self.assertIsNone(args[5])

    def test_error_de_turso_no_muestra_pin_ni_url(self):
        app = _app()
        producto = _producto(cantidad=1)
        with app.test_request_context("/"):
            preparar_venta([{"producto_id": 228, "cantidad": 1}], modo="nuevo")
            with patch.object(comp_venta, "cargar_productos", _fake_cargar([producto])), \
                 patch.object(comp_venta, "_generar_pin", return_value="4321"), \
                 patch.object(comp_venta, "confirmar_pedido",
                              side_effect=[RuntimeError("DB caída"),
                                           self._confirmacion()]):
                comp_venta.responder("", [])
                comp_venta.responder("continuar", [])
                comp_venta.responder("Ana", [])
                comp_venta.responder("0999999999", [])
                respuesta, fase, _ = comp_venta.responder("sí", [])
                etapa = session["venta_actual"]["etapa"]
                respuesta_ok, fase_ok, _ = comp_venta.responder("reintentar", [])

        self.assertEqual(fase, "venta")
        self.assertIn("reintentar", respuesta.lower())
        self.assertNotIn("4321", respuesta)
        self.assertNotIn("api.whatsapp.com", respuesta)
        self.assertEqual(etapa, "confirmar")
        self.assertEqual(fase_ok, "atencion")
        self.assertIn("NG2026010100001", respuesta_ok)

    def test_afiliado_id_de_sesion(self):
        app = _app()
        producto = _producto()
        with app.test_request_context("/"):
            session["afiliado_id"] = 42
            preparar_venta([{"producto_id": 228, "cantidad": 1}], modo="nuevo")
            with patch.object(comp_venta, "cargar_productos", _fake_cargar([producto])), \
                 patch.object(comp_venta, "_generar_pin", return_value="1111"), \
                 patch.object(comp_venta, "confirmar_pedido",
                              return_value={"factura_id": "NGx", "cliente_id": 1,
                                            "pin": "1111"}) as mock:
                comp_venta.responder("", [])
                comp_venta.responder("continuar", [])
                comp_venta.responder("Ana", [])
                comp_venta.responder("0999999999", [])
                comp_venta.responder("sí", [])
                self.assertEqual(mock.call_args.args[5], 42)

    def test_pin_de_cuatro_digitos(self):
        pin = comp_venta._generar_pin()
        self.assertEqual(len(pin), 4)
        self.assertTrue(1000 <= int(pin) <= 9999)

    def test_filtro_disponibilidad_desactivado_permite_vender_sin_stock(self):
        app = _app()
        producto = _producto(stock=0, oculto=1)
        with app.test_request_context("/"):
            preparar_venta([{"producto_id": 228, "cantidad": 1}], modo="nuevo")
            with patch.object(comp_venta, "cargar_productos", _fake_cargar([producto])), \
                 patch.object(comp_tratamiento, "FILTRAR_DISPONIBILIDAD", False):
                respuesta, fase, _ = comp_venta.responder("", [])
        self.assertEqual(fase, "venta")
        self.assertIn("Aloe Flax Elixir", respuesta)
        self.assertIn("sin stock", respuesta)

    def test_filtro_disponibilidad_activado_omite_no_disponibles(self):
        app = _app()
        oculto = _producto(228, "Producto Oculto", stock=10, oculto=1)
        agotado = _producto(229, "Producto Agotado", stock=0, oculto=0)
        visible = _producto(230, "Producto Visible", stock=5, oculto=0)
        with app.test_request_context("/"):
            preparar_venta([{"producto_id": 228}, {"producto_id": 229},
                            {"producto_id": 230}], modo="nuevo")
            with patch.object(comp_venta, "cargar_productos",
                              _fake_cargar([oculto, agotado, visible])), \
                 patch.object(comp_tratamiento, "FILTRAR_DISPONIBILIDAD", True):
                respuesta, fase, _ = comp_venta.responder("", [])
        self.assertEqual(fase, "venta")
        self.assertIn("Producto Visible", respuesta)
        self.assertNotIn("Producto Oculto", respuesta)
        self.assertNotIn("Producto Agotado", respuesta)
        self.assertIn("Quité 2", respuesta)


class WhatsAppTest(unittest.TestCase):
    def test_mensaje_y_url(self):
        items = [{"nombre": "Aloe Flax", "cantidad": 2, "subtotal": 19.0}]
        mensaje = construir_mensaje("NG2026010100001", "4321", "Ana Pérez",
                                    "0999999999", items, 19.0, 0.0, 19.0)
        self.assertIn("N° de pedido: NG2026010100001", mensaje)
        self.assertIn("*4321*", mensaje)
        self.assertIn("Ana Pérez", mensaje)
        self.assertIn("0999999999", mensaje)
        self.assertIn("Aloe Flax x2", mensaje)
        self.assertIn("Total a pagar: $19.00", mensaje)
        self.assertNotIn("Descuento Promo", mensaje)

        url = construir_url(mensaje)
        partes = urlparse(url)
        self.assertEqual(partes.netloc, "api.whatsapp.com")
        self.assertEqual(partes.path, "/send/")
        query = parse_qs(partes.query)
        self.assertEqual(query["phone"], ["593963379526"])
        self.assertEqual(query["type"], ["phone_number"])
        self.assertEqual(query["app_absent"], ["0"])
        self.assertEqual(unquote(query["text"][0]), mensaje)

    def test_mensaje_con_descuento(self):
        items = [{"nombre": "Aloe Flax", "cantidad": 2, "subtotal": 15.0}]
        mensaje = construir_mensaje("NG1", "1111", "Ana", "099", items,
                                    20.0, 5.0, 15.0)
        self.assertIn("Subtotal: $20.00", mensaje)
        self.assertIn("Descuento Promo: -$5.00", mensaje)
        self.assertIn("Total a pagar: $15.00", mensaje)


class PreparacionTest(unittest.TestCase):
    def test_semilla_nueva_y_consumo(self):
        app = _app()
        with app.test_request_context("/"):
            preparar_venta([{"producto_id": 228, "cantidad": 2}], modo="nuevo")
            seed = consumir_seed()
            self.assertEqual(seed["modo"], "nuevo")
            self.assertEqual(seed["items"][0]["cantidad"], 2)
            self.assertIsNone(consumir_seed())

    def test_marcar_agregando_cambia_el_modo(self):
        app = _app()
        with app.test_request_context("/"):
            marcar_agregando()
            preparar_venta([{"producto_id": 228, "cantidad": 1}])
            seed = consumir_seed()
            self.assertEqual(seed["modo"], "agregar")


class DatabaseVentaTest(unittest.TestCase):
    def test_carga_productos_resuelve_y_agrupa(self):
        async def fake_consultar(sql, parametros):
            if "producto_categoria" in sql:
                return [(228, "Aloe Flax", 9.5, "aloe-slug", 12, 1,
                         "2x1", 15.0, "promo")]
            return [(228, "aloe-slug", "Aloe Flax")]

        with patch.object(database, "_consultar", fake_consultar):
            productos = asyncio.run(database.cargar_productos([
                {"slug": "aloe-slug", "cantidad": 1},
                {"nombre": "Aloe Flax", "cantidad": 2},
            ]))

        self.assertEqual(len(productos), 1)
        self.assertEqual(productos[0]["id"], 228)
        self.assertEqual(productos[0]["cantidad"], 3)
        self.assertEqual(productos[0]["tipo_promo"], "2x1")
        self.assertEqual(productos[0]["valor_promo"], 15.0)

    def test_sin_items_no_consulta(self):
        with patch.object(database, "_consultar",
                          side_effect=AssertionError("no debe consultar")):
            self.assertEqual(asyncio.run(database.cargar_productos([])), [])

    def test_confirmar_pedido_en_un_batch(self):
        class _Resultado:
            def __init__(self, rowid=None):
                self.last_insert_rowid = rowid

        class _DB:
            def __init__(self):
                self.sentencias = None

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def batch(self, sentencias):
                self.sentencias = sentencias
                return [_Resultado(55)] + [_Resultado(None)
                                           for _ in sentencias[1:]]

        db = _DB()
        items = [{"producto_id": 228, "cantidad": 2, "precio_unitario": 9.5,
                  "subtotal": 19.0}]

        async def contar_tres(prefijo):
            return 3

        with patch.object(database, "_contar_facturas", new=contar_tres), \
             patch.object(database, "_prefijo_factura", return_value="NG20260101"), \
             patch.object(database.libsql_client, "create_client",
                          lambda **kwargs: db):
            resultado = asyncio.run(database.confirmar_pedido(
                items, 19.0, 0.0, 19.0, "1234", None,
                fecha=datetime(2026, 1, 1)))

        self.assertEqual(resultado["factura_id"], "NG2026010100004")
        self.assertEqual(resultado["cliente_id"], 55)
        self.assertEqual(resultado["pin"], "1234")
        self.assertIn("INSERT INTO clientes", db.sentencias[0].sql)
        self.assertIn("INSERT INTO facturas", db.sentencias[1].sql)
        self.assertIn("last_insert_rowid()", db.sentencias[1].sql)
        self.assertEqual(db.sentencias[1].args[0], "NG2026010100004")
        self.assertEqual(db.sentencias[1].args[5], "1234")
        self.assertIn("INSERT INTO factura_items", db.sentencias[2].sql)
        self.assertEqual(db.sentencias[2].args[0], "NG2026010100004")
        self.assertEqual(db.sentencias[2].args[1], 228)
        self.assertEqual(db.sentencias[2].args[2], 2)

    def test_confirmar_pedido_error_revierte_y_relanza(self):
        class _DB:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def batch(self, sentencias):
                raise RuntimeError("falló el batch")

        async def contar_cero(prefijo):
            return 0

        with patch.object(database, "_contar_facturas", new=contar_cero), \
             patch.object(database, "_prefijo_factura", return_value="NG20260101"), \
             patch.object(database.libsql_client, "create_client",
                          lambda **kwargs: _DB()):
            with self.assertRaises(RuntimeError):
                asyncio.run(database.confirmar_pedido(
                    [{"producto_id": 228, "cantidad": 1,
                      "precio_unitario": 9.5, "subtotal": 9.5}],
                    9.5, 0.0, 9.5, "1234"))

    def test_confirmar_sin_items_falla(self):
        with self.assertRaises(ValueError):
            asyncio.run(database.confirmar_pedido([], 0, 0, 0, "1234"))

    def test_prefijo_formato(self):
        self.assertEqual(database._prefijo_factura(datetime(2026, 3, 4)),
                         "NG20260304")

    def test_sql_solo_lectura_y_promos_min(self):
        for sql in (database.SQL_RESOLVER, database.SQL_PRODUCTOS):
            self.assertTrue(sql.strip().upper().startswith("SELECT"))
            for prohibida in ("INSERT", "UPDATE", "DELETE", "CREATE", "ALTER", "DROP"):
                self.assertNotIn(prohibida, sql.upper())
        self.assertIn("MIN(pc.tipo_promo)", database.SQL_PRODUCTOS)
        self.assertIn("MIN(pc.valor_promo)", database.SQL_PRODUCTOS)


class EntradasTest(unittest.TestCase):
    def test_tratamiento_prepara_venta(self):
        app = _app()
        enfermedad = {
            "id": 1, "nombre": "E", "codigo_cie10": None, "puntuacion": 1.0,
            "coincidencias": 1, "sintomas": [],
        }
        tratamiento = _tratamiento_para_venta()
        async def fake_enfermedades(ids, limite=3): return [enfermedad]
        async def fake_tratamientos(ids): return {1: [tratamiento]}
        async def fake_precauciones(ids): return {1: ["Precaución"]}

        with app.test_request_context("/"):
            session[historial.CLAVE_SESION] = _estado_clinico()
            with patch.object(comp_tratamiento, "buscar_enfermedades", fake_enfermedades), \
                 patch.object(comp_tratamiento, "buscar_tratamientos", fake_tratamientos), \
                 patch.object(comp_tratamiento, "buscar_precauciones", fake_precauciones):
                comp_tratamiento.responder("ok", [])
                respuesta, fase, _ = comp_tratamiento.responder("sí, lo quiero", [])
                seed = session.get("venta_seed")

        self.assertEqual(fase, "venta")
        self.assertEqual(seed["modo"], "nuevo")
        self.assertEqual(seed["items"], [{"producto_id": 228, "cantidad": 1}])
        self.assertIn("venta", respuesta.lower())

    def test_producto_prepara_venta(self):
        app = _app()
        producto = {
            "nombre": "Aloe Flax Elixir 450ml", "marca": "Pronavit",
            "descripcion": "x", "precio": "$9.50",
            "enlace": "https://www.naturesgreenec.com/producto/aloe-flax",
            "para_que_sirve": "x", "disponible": True,
        }

        async def fake_buscar(termino, necesidad="", presentacion=""):
            return [producto]

        def fake_extraer(mensaje, contexto="", producto_vigente="", necesidad_vigente=""):
            return {"termino": "aloe", "necesidad": "", "intencion": "venta",
                    "requiere_web": False, "busqueda": [], "fallo": False,
                    "limite_diario": False}

        with app.test_request_context("/"):
            with patch.object(comp_producto, "extraer_termino", fake_extraer), \
                 patch.object(comp_producto, "buscar_producto", fake_buscar), \
                 patch.object(comp_producto, "generar_respuesta_vendedor",
                              return_value="Te recomiendo Aloe Flax Elixir 450ml."), \
                 patch.object(comp_producto, "buscar_en_web", return_value=[]):
                respuesta, fase, _ = comp_producto.responder(
                    "quiero comprar aloe", [])
                seed = session.get("venta_seed")

        self.assertEqual(fase, "venta")
        self.assertEqual(seed["modo"], "nuevo")
        self.assertEqual(seed["items"][0]["nombre"], "Aloe Flax Elixir 450ml")
        self.assertEqual(seed["items"][0]["slug"], "aloe-flax")


class HandoffVentaTest(unittest.TestCase):
    def test_reconoce_frases_de_agregar(self):
        for frase in ("agrega también vitamina E",
                      "añade también zinc",
                      "suma también omega",
                      "quiero también magnesio"):
            self.assertTrue(comp_venta._quiere_agregar(frase), frase)

    def test_agrega_tambien_suma_el_producto_al_carrito(self):
        app = _app()
        aloe = _producto(pid=228, nombre="Aloe Flax Elixir", precio1=9.5)
        vitamina = _producto(pid=775, nombre="Vitamina E 400 UI", precio1=12.0)
        llamadas = []

        def fake_producto(mensaje, historial):
            llamadas.append(mensaje)
            preparar_venta([{"producto_id": 775, "cantidad": 1}], modo="agregar")
            return "Encontré Vitamina E", "venta", []

        with app.test_request_context("/"):
            preparar_venta([{"producto_id": 228, "cantidad": 1}], modo="nuevo")
            with patch.object(comp_venta, "cargar_productos",
                              _fake_cargar([aloe, vitamina])), \
                 patch.object(comp_venta, "responder_producto", fake_producto):
                comp_venta.responder("", [])
                respuesta, fase, _ = comp_venta.responder(
                    "agrega también vitamina E 400", [])
                seed = session.get("venta_seed")

            with patch.object(comp_venta, "cargar_productos",
                              _fake_cargar([aloe, vitamina])):
                respuesta2, fase2, _ = comp_venta.responder("continuar", [])

        self.assertEqual(fase, "venta")
        self.assertIsNone(seed)
        self.assertEqual(llamadas, ["agrega también vitamina E 400"])
        self.assertIn("Vitamina E", respuesta)
        self.assertIn("Aloe Flax", respuesta)
        self.assertEqual(fase2, "venta")
        self.assertIn("nombre completo", respuesta2.lower())
        self.assertNotIn("Resumen de tu pedido", respuesta2)

    def test_producto_a_venta_conserva_pon_2(self):
        app = _app()
        producto = _producto(pid=721, nombre="Pankreolive 170mg",
                             precio1=20.0, cantidad=1)

        def producto_falso(mensaje, historial):
            preparar_venta([{"producto_id": 721, "cantidad": 1}], modo="nuevo")
            return "Pankreolive 170mg disponible", "venta", []

        with app.test_request_context("/"):
            with patch.dict(flujo.FASES, {"producto": producto_falso}), \
                 patch.object(comp_venta, "cargar_productos",
                              _fake_cargar([producto])):
                respuesta, fase, _ = flujo.despachar(
                    "producto", "lo quiero comprar", [])
                self.assertEqual(fase, "venta")
                self.assertIn("Resumen de tu pedido", respuesta)
                self.assertIn("Pankreolive", respuesta)
                self.assertIn("cantidad: 1", respuesta)

                respuesta2, fase2, _ = flujo.despachar("venta", "pon 2", [])
                self.assertEqual(fase2, "venta")
                self.assertIn("cantidad: 2", respuesta2)
                self.assertIn("$40.00", respuesta2)

    def test_tratamiento_a_venta_muestra_resumen_en_el_mismo_turno(self):
        app = _app()
        producto = _producto(pid=228, nombre="Aloe Flax Elixir",
                             precio1=9.5, cantidad=1)
        enfermedad = {
            "id": 1, "nombre": "E", "codigo_cie10": None, "puntuacion": 1.0,
            "coincidencias": 1, "sintomas": [],
        }
        tratamiento = _tratamiento_para_venta()

        async def fake_enfermedades(ids, limite=3):
            return [enfermedad]

        async def fake_tratamientos(ids):
            return {1: [tratamiento]}

        async def fake_precauciones(ids):
            return {1: ["Precaución"]}

        with app.test_request_context("/"):
            session[historial.CLAVE_SESION] = _estado_clinico()
            with patch.object(comp_tratamiento, "buscar_enfermedades",
                              fake_enfermedades), \
                 patch.object(comp_tratamiento, "buscar_tratamientos",
                              fake_tratamientos), \
                 patch.object(comp_tratamiento, "buscar_precauciones",
                              fake_precauciones), \
                 patch.object(comp_venta, "cargar_productos",
                              _fake_cargar([producto])):
                comp_tratamiento.responder("ok", [])
                respuesta, fase, _ = flujo.despachar(
                    "tratamiento", "sí, lo quiero", [])

        self.assertEqual(fase, "venta")
        self.assertIn("Resumen de tu pedido", respuesta)
        self.assertIn("Aloe Flax", respuesta)


if __name__ == "__main__":
    unittest.main()
