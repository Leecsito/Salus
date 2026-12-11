"""Tests de solo lectura del vendedor: stock (punto 3)."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from producto import producto, vendedor


def _producto(nombre="Producto", disponible=True, precio="$1.00"):
    return {
        "nombre": nombre, "marca": "Marca", "descripcion": "descripcion",
        "para_que_sirve": "estres", "precio": precio, "enlace": "https://x",
        "disponible": disponible,
    }


class StockVendedorTest(unittest.TestCase):
    def test_campos_incluyen_disponible(self):
        self.assertIn("disponible", vendedor.CAMPOS_VENDEDOR)

    def test_prompt_incluye_stock_y_disponible(self):
        capturado = {}

        def fake_groq(messages, temperature=0.3):
            capturado["prompt"] = messages[0]["content"]
            return SimpleNamespace(choices=[SimpleNamespace(
                message=SimpleNamespace(content="Tenemos el producto."))])

        with patch.object(vendedor, "llamar_groq", fake_groq):
            vendedor.generar_respuesta_vendedor(
                "algo para el estres", "estres", "estres",
                [_producto(disponible=False)], "", [], False)

        self.assertIn('"disponible": false', capturado["prompt"])
        self.assertIn("STOCK", capturado["prompt"])
        self.assertIn("NO lo presentes como disponible", capturado["prompt"])

    def test_respaldo_sin_llm_avisa_sin_stock(self):
        texto = producto._respuesta_sin_llm("estres", [_producto(disponible=False)], False)
        self.assertIn("No está disponible", texto)

    def test_respaldo_sin_llm_prefiere_disponibles(self):
        resultados = [_producto("Agotado", disponible=False), _producto("Disponible", disponible=True)]
        texto = producto._respuesta_sin_llm("estres", resultados, False)
        self.assertIn("Disponible", texto)
        self.assertNotIn("Agotado", texto)


class ClaimsYEstiloTest(unittest.TestCase):
    def _generar(self, respuesta_llm, resultados, necesidad="estrés"):
        def fake_groq(messages, temperature=0.3):
            return SimpleNamespace(choices=[SimpleNamespace(
                message=SimpleNamespace(content=respuesta_llm))])
        with patch.object(vendedor, "llamar_groq", fake_groq):
            return vendedor.generar_respuesta_vendedor(
                "consulta", necesidad, necesidad, resultados, "", [], False)

    def test_normaliza_markdown_promesas_y_mayuscula(self):
        p = _producto("Producto")
        texto = self._generar("**el producto** cuesta $1.00. ¿quieres agregarlo al carrito?", [p])
        self.assertTrue(texto.startswith("El Producto"))
        self.assertNotIn("carrito", texto.lower())
        self.assertNotIn("**", texto)

    def test_ficha_generica_solo_datos(self):
        p = _producto("Mucolipto Jarabe 120 ml")
        p["para_que_sirve"] = "Acompaña la calma y el equilibrio"
        p["descripcion"] = "Acompaña la calma y el equilibrio"
        texto = self._generar("ayuda a recuperar la calma y el equilibrio", [p])
        self.assertIn("Mucolipto Jarabe 120 ml", texto)
        self.assertIn("$1.00", texto)
        self.assertNotIn("ayuda", texto.lower())
        self.assertNotIn("calma", texto.lower())

    def test_necesidad_no_respaldada_se_neutraliza(self):
        p = _producto("Glicinato de Magnesio", disponible=False)
        p["para_que_sirve"] = "El magnesio contribuye al funcionamiento normal de músculos y nervios"
        texto = self._generar("es buena opción para aliviar el dolor de cabeza", [p],
                              necesidad="dolor de cabeza")
        self.assertNotIn("aliviar", texto.lower())
        self.assertNotIn("dolor de cabeza", texto.lower())
        self.assertIn("Glicinato de Magnesio", texto)

    def test_ficha_especifica_conserva_claim_literal(self):
        p = _producto("Strestop Gotas")
        p["para_que_sirve"] = "coadyuvante en síntomas de estrés, nerviosismo y ansiedad"
        respuesta = "strestop gotas es coadyuvante en síntomas de estrés, nerviosismo y ansiedad."
        texto = self._generar(respuesta, [p])
        self.assertIn("coadyuvante", texto)
        self.assertTrue(texto[0].isupper())

    def test_no_lidera_con_generico_si_hay_especifico(self):
        generico = _producto("Mucolipto")
        generico["para_que_sirve"] = "Acompaña la calma y el equilibrio"
        generico["descripcion"] = "Acompaña la calma y el equilibrio"
        especifico = _producto("Strestop")
        especifico["para_que_sirve"] = "coadyuvante en síntomas de estrés"
        texto = self._generar("Mucolipto es ideal para la calma.", [generico, especifico])
        self.assertNotIn("Mucolipto", texto)
        self.assertIn("Strestop", texto)


class ResilienciaProductoTest(unittest.TestCase):
    def test_fallo_de_turso_no_propaga_excepcion(self):
        with patch.object(producto, "ejecutar_busqueda_producto",
                          side_effect=RuntimeError("Turso caído")):
            respuesta, fase, historial = producto.responder("¿Tienen omega 3?", [])

        self.assertEqual(fase, "producto")
        self.assertIn("catálogo", respuesta.lower())
        self.assertIsInstance(historial, list)


class NombreExactoTest(unittest.TestCase):
    def test_antepone_nombre_del_catalogo_si_el_llm_no_lo_menciona(self):
        producto_dict = _producto("Vitaminas K2+d3 40.5 g 90 C?psulas")
        texto = vendedor._normalizar_respuesta(
            "Tengo una opci?n para ti: vitamina D3 y K2.", [producto_dict], "")
        self.assertIn("Vitaminas K2+d3 40.5 g 90 C?psulas", texto)


if __name__ == "__main__":
    unittest.main()
