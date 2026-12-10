"""Simulación de pedidos para la evaluación (EVAL_SIMULAR_PEDIDO)."""
import asyncio
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from venta import database as venta_db

_ITEMS = [{"producto_id": 806, "cantidad": 2, "precio_unitario": 10.0,
           "subtotal": 20.0}]


@contextmanager
def _simulando(activo=True):
    with patch.object(venta_db, "EVAL_SIMULAR_PEDIDO", activo):
        yield


class TestSimulacionPedido(unittest.TestCase):
    def test_simulacion_no_escribe_en_turso(self):
        def crear_cliente_prohibido(*args, **kwargs):
            raise AssertionError("EVAL_SIMULAR_PEDIDO no debe abrir Turso")

        with _simulando(), \
             patch.object(venta_db.libsql_client, "create_client",
                          side_effect=crear_cliente_prohibido), \
             patch.object(venta_db, "_consultar",
                          side_effect=AssertionError("no debe consultar Turso")):
            resultado = asyncio.run(venta_db.confirmar_pedido(
                _ITEMS, 20.0, 0.0, 20.0, "4721"))

        self.assertTrue(resultado["factura_id"].startswith("NGSIM"))
        self.assertEqual(resultado["pin"], "4721")
        self.assertTrue(resultado["simulado"])

    def test_simulacion_genera_secuencia_creciente(self):
        with _simulando():
            primero = asyncio.run(venta_db.confirmar_pedido(
                _ITEMS, 20.0, 0.0, 20.0, "1111"))
            segundo = asyncio.run(venta_db.confirmar_pedido(
                _ITEMS, 20.0, 0.0, 20.0, "2222"))
        self.assertNotEqual(primero["factura_id"], segundo["factura_id"])
        self.assertGreater(segundo["factura_id"], primero["factura_id"])
        self.assertTrue(primero["factura_id"].startswith("NGSIM"))
        self.assertIn("20", primero["factura_id"])  # contiene la fecha

    def test_apagado_usa_el_camino_real(self):
        def contar_prohibido(_):
            raise AssertionError("con la bandera apagada debe consultar Turso")

        with _simulando(False), \
             patch.object(venta_db, "_contar_facturas",
                          side_effect=contar_prohibido):
            with self.assertRaises(AssertionError):
                asyncio.run(venta_db.confirmar_pedido(
                    _ITEMS, 20.0, 0.0, 20.0, "9999"))


if __name__ == "__main__":
    unittest.main()
