"""Salud (/api/health) y protección de /api/logs con LOGS_TOKEN."""
import unittest
from unittest.mock import patch

import app as salus_app


class TestHealth(unittest.TestCase):
    def setUp(self):
        salus_app.app.config["TESTING"] = True
        self.client = salus_app.app.test_client()

    def test_health_responde_ok_sin_llamar_groq(self):
        with patch.object(salus_app, "ping_turso",
                          side_effect=AssertionError("health no debe llamar a Turso")):
            respuesta = self.client.get("/api/health")
        self.assertEqual(respuesta.status_code, 200)
        datos = respuesta.get_json()
        self.assertEqual(datos["status"], "ok")
        self.assertIn("modo_prueba", datos)
        self.assertIn("kb_busqueda", datos)
        self.assertIn("eval_simular_pedido", datos)

    def test_health_deep_ok(self):
        async def ping_ok():
            return True

        with patch.object(salus_app, "ping_turso", new=ping_ok):
            respuesta = self.client.get("/api/health?deep=1")
        self.assertEqual(respuesta.status_code, 200)
        datos = respuesta.get_json()
        self.assertEqual(datos["status"], "ok")
        self.assertEqual(datos["turso"], "ok")
        self.assertIn("modo_prueba", datos)
        self.assertIn("eval_simular_pedido", datos)

    def test_health_deep_turso_caido_devuelve_503_json(self):
        async def ping_falla():
            raise RuntimeError("Turso no disponible")

        with patch.object(salus_app, "ping_turso", new=ping_falla):
            respuesta = self.client.get("/api/health?deep=1")
        self.assertEqual(respuesta.status_code, 503)
        self.assertEqual(respuesta.get_json(),
                         {"status": "degradado", "turso": "error"})
        self.assertEqual(respuesta.mimetype, "application/json")


class TestLogsToken(unittest.TestCase):
    def setUp(self):
        salus_app.app.config["TESTING"] = True
        self.client = salus_app.app.test_client()

    def test_sin_logs_token_sigue_abierto(self):
        with patch.object(salus_app, "LOGS_TOKEN", ""):
            respuesta = self.client.get("/api/logs?limit=1")
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("logs", respuesta.get_json())

    def test_con_logs_token_exige_token(self):
        with patch.object(salus_app, "LOGS_TOKEN", "secreto-de-prueba"):
            sin_token = self.client.get("/api/logs")
            token_malo = self.client.get("/api/logs?token=otro")
            por_query = self.client.get("/api/logs?token=secreto-de-prueba")
            por_header = self.client.get(
                "/api/logs", headers={"X-Logs-Token": "secreto-de-prueba"})
        self.assertEqual(sin_token.status_code, 401)
        self.assertEqual(token_malo.status_code, 401)
        self.assertEqual(sin_token.mimetype, "application/json")
        self.assertEqual(por_query.status_code, 200)
        self.assertEqual(por_header.status_code, 200)

    def test_limpiar_logs_tambien_exige_token(self):
        with patch.object(salus_app, "LOGS_TOKEN", "secreto-de-prueba"):
            sin_token = self.client.post("/api/logs/clear")
            con_token = self.client.post(
                "/api/logs/clear", headers={"X-Logs-Token": "secreto-de-prueba"})
        self.assertEqual(sin_token.status_code, 401)
        self.assertEqual(con_token.status_code, 200)


if __name__ == "__main__":
    unittest.main()
