"""Selector de proveedor LLM: Groq (producción) u Ollama local."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from core import config
from core import groq_cliente as cliente


class _RespuestaHTTP:
    status_code = 200

    def __init__(self, contenido="respuesta"):
        self._contenido = contenido

    def raise_for_status(self):
        return None

    def json(self):
        return {"choices": [{"message": {"content": self._contenido}}]}


class SelectorProveedorTest(unittest.TestCase):
    def test_ollama_dialogo_usa_modelo_de_dialogo(self):
        with patch.object(cliente, "LLM_PROVIDER", "ollama"), \
             patch.object(cliente, "OLLAMA_URL", "http://localhost:11434/v1"), \
             patch.object(cliente, "OLLAMA_MODELO_DIALOGO", "modelo-dialogo"), \
             patch.object(cliente, "OLLAMA_MODELO_EXTRACTOR", "modelo-extractor"), \
             patch.object(cliente.httpx, "post",
                          return_value=_RespuestaHTTP("hola")) as post:
            respuesta = cliente.llamar_groq(
                [{"role": "user", "content": "hola"}], model=cliente.MODELO)

        self.assertEqual(respuesta.choices[0].message.content, "hola")
        self.assertEqual(post.call_args.kwargs["json"]["model"], "modelo-dialogo")
        self.assertEqual(post.call_args.args[0],
                         "http://localhost:11434/v1/chat/completions")

    def test_ollama_extractor_usa_modelo_extractor_y_json(self):
        with patch.object(cliente, "LLM_PROVIDER", "ollama"), \
             patch.object(cliente, "OLLAMA_URL", "http://localhost:11434/v1"), \
             patch.object(cliente, "OLLAMA_MODELO_DIALOGO", "modelo-dialogo"), \
             patch.object(cliente, "OLLAMA_MODELO_EXTRACTOR", "modelo-extractor"), \
             patch.object(cliente.httpx, "post",
                          return_value=_RespuestaHTTP('{"ok": true}')) as post:
            respuesta = cliente.llamar_groq(
                [{"role": "user", "content": "extrae"}],
                model=cliente.MODELO_EXTRACCION,
                response_format={"type": "json_object"})

        self.assertEqual(respuesta.choices[0].message.content, '{"ok": true}')
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["model"], "modelo-extractor")
        self.assertEqual(payload["response_format"], {"type": "json_object"})

    def test_groq_sigue_usando_su_cliente_y_rotacion(self):
        creado = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(
                create=lambda **kwargs: SimpleNamespace(
                    choices=[SimpleNamespace(
                        message=SimpleNamespace(content="groq"))]))))
        with patch.object(cliente, "LLM_PROVIDER", "groq"), \
             patch.object(cliente, "API_KEYS", ["k1"]), \
             patch.object(cliente, "obtener_cliente", return_value=creado) as obtener, \
             patch.object(cliente.httpx, "post",
                          side_effect=AssertionError("no debe llamar a Ollama")):
            respuesta = cliente.llamar_groq(
                [{"role": "user", "content": "hola"}], model=cliente.MODELO)

        self.assertEqual(respuesta.choices[0].message.content, "groq")
        self.assertEqual(obtener.call_count, 1)


class ConfigProveedorTest(unittest.TestCase):
    def test_proveedor_invalido_falla(self):
        with patch.object(config, "LLM_PROVIDER", "otro"), \
             patch.object(config, "TURSO_URL", "https://db"), \
             patch.object(config, "TURSO_TOKEN", "token"), \
             patch.object(config, "SECRET_KEY", "secret"), \
             patch.object(config, "MODO_PRUEBA", False):
            with self.assertRaises(EnvironmentError) as ctx:
                config.validar_config()
        self.assertIn("LLM_PROVIDER", str(ctx.exception))

    def test_ollama_no_exige_groq_keys(self):
        with patch.object(config, "LLM_PROVIDER", "ollama"), \
             patch.object(config, "API_KEYS", []), \
             patch.object(config, "OLLAMA_URL", "http://localhost:11434/v1"), \
             patch.object(config, "OLLAMA_MODELO_DIALOGO", "qwen2.5:7b"), \
             patch.object(config, "OLLAMA_MODELO_EXTRACTOR", "qwen2.5:7b"), \
             patch.object(config, "TURSO_URL", "https://db"), \
             patch.object(config, "TURSO_TOKEN", "token"), \
             patch.object(config, "SECRET_KEY", "secret"), \
             patch.object(config, "MODO_PRUEBA", False):
            config.validar_config()


if __name__ == "__main__":
    unittest.main()
