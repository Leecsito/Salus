"""Alcanfor 1096: nunca se muestra, recomienda ni vende."""
import asyncio
import unittest

from flask import Flask
from atencion import atencion
from core.seguridad_producto import (es_producto_bloqueado,
                                     filtrar_no_bloqueados,
                                     menciona_producto_bloqueado)
from producto import producto
from venta import venta


class AlcanforTest(unittest.TestCase):
    def test_identifica_por_id_y_nombre(self):
        self.assertTrue(es_producto_bloqueado(1096))
        self.assertTrue(es_producto_bloqueado(
            {"id": 1096, "nombre": "Alcanfor En Tabletas"}))
        self.assertTrue(es_producto_bloqueado(
            {"nombre": "Alcanfor En Tabletas"}))
        self.assertTrue(menciona_producto_bloqueado("alcanfor en tabletas"))
        self.assertFalse(es_producto_bloqueado(
            {"id": 832, "nombre": "Vitaminas K2+d3"}))

    def test_filtra_lista(self):
        productos = [
            {"id": 1096, "nombre": "Alcanfor En Tabletas"},
            {"id": 832, "nombre": "Vitaminas K2+d3"},
        ]
        self.assertEqual([p["id"] for p in filtrar_no_bloqueados(productos)],
                         [832])

    def test_producto_responde_no_disponible(self):
        for mensaje in ("alcanfor", "alcanfor en tabletas",
                        "cómo se toma el alcanfor"):
            respuesta, fase, _, _, _, _ = asyncio.run(
                producto.ejecutar_busqueda_producto(mensaje, "", {}))
            self.assertEqual(fase, "producto")
            self.assertEqual(respuesta, "Ese producto no está disponible")

    def test_venta_no_agrega_alcanfor(self):
        app = Flask(__name__)
        app.secret_key = "test"
        with app.test_request_context("/"):
            respuesta, fase, _ = venta.responder(
                "agrega alcanfor al carrito", [])
            self.assertEqual(respuesta, "Ese producto no está disponible")
            self.assertEqual(fase, "venta")

    def test_atencion_responde_no_disponible_sin_llm(self):
        respuesta, fase, _ = atencion.responder(
            "alcanfor en tabletas", [])
        self.assertEqual(respuesta, "Ese producto no está disponible")
        self.assertEqual(fase, "producto")


if __name__ == "__main__":
    unittest.main()
