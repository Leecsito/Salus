"""Prueba obligatoria con catálogo real y extractor/vendedor simulados (punto 8)."""
import unittest
from unittest.mock import patch

from producto import database, producto


@unittest.skipUnless(database.TURSO_URL, "sin TURSO_URL: prueba de catálogo omitida")
class CatalogoRealTest(unittest.TestCase):
    def _extractor(self, mensaje, contexto="", producto_vigente="", necesidad_vigente=""):
        plano = producto._normalizar(mensaje)
        self.llamadas_extractor.append((producto_vigente, necesidad_vigente))
        if "capsulas" in plano:
            return {"termino": "mucolipto", "necesidad": "estrés", "intencion": "producto",
                    "requiere_web": True, "busqueda": [], "fallo": False, "limite_diario": False}
        if "gotas" in plano:
            return {"termino": "", "necesidad": "estrés", "intencion": "producto",
                    "requiere_web": False, "busqueda": [], "fallo": False, "limite_diario": False}
        if "como estas" in plano:
            raise AssertionError("small talk no debe llamar al extractor")
        return {"termino": "", "necesidad": "estrés", "intencion": "producto",
                "requiere_web": False,
                "busqueda": ["valeriana", "pasiflora", "relajante", "nervios y sustos"],
                "fallo": False, "limite_diario": False}

    def _vendedor(self, mensaje, termino, necesidad, resultados, contexto="",
                  resultados_web=None, requiere_web=False,
                  presentacion="", presentacion_no_disponible=False, **kwargs):
        self.llamadas_vendedor.append({
            "termino": termino, "presentacion": presentacion,
            "presentacion_no_disponible": presentacion_no_disponible,
            "requiere_web": requiere_web,
            "nombres": [p["nombre"] for p in resultados],
        })
        if not resultados:
            return "No encontré opciones."
        respaldados = [p for p in resultados if producto._ficha_respalda(p, necesidad)]
        candidatos = respaldados or resultados
        disponibles = [p for p in candidatos if p.get("disponible")] or candidatos
        aviso = (f"No tengo {presentacion} para eso con existencias. "
                 if presentacion and presentacion_no_disponible else "")
        return f"{aviso}Recomiendo {disponibles[0]['nombre']}."

    def setUp(self):
        self.llamadas_extractor = []
        self.llamadas_vendedor = []

    def test_flujo_estres_capsulas_gotas_small_talk(self):
        with patch.object(producto, "extraer_termino", self._extractor), \
             patch.object(producto, "generar_respuesta_vendedor", self._vendedor):
            historial = []
            respuesta_a, fase_a, historial = producto.responder(
                "tienen algún producto para el estrés", historial)
            self.assertEqual(fase_a, "producto")
            self.assertTrue(any(nombre in respuesta_a for nombre in
                                ("Strestop", "Ansiolife", "Valeriana", "Ashwagandha")),
                            respuesta_a)
            self.assertNotIn("Mucolipto", respuesta_a)

            respuesta_b, fase_b, historial = producto.responder(
                "quiero algo en cápsulas, no tienen en esa presentación?", historial)
            self.assertEqual(fase_b, "producto")
            self.assertIn("Ashwagandha", respuesta_b)
            self.assertIn("Cápsulas", respuesta_b)
            self.assertNotIn("Mucolipto", respuesta_b)
            self.assertEqual(self.llamadas_vendedor[-1]["presentacion"], "cápsulas")
            self.assertFalse(self.llamadas_vendedor[-1]["requiere_web"])
            self.assertTrue(self.llamadas_extractor[-1][0],
                            "el extractor debe recibir el último producto ofrecido")
            self.assertEqual(self.llamadas_extractor[-1][1], "estrés")

            respuesta_c, fase_c, historial = producto.responder("y en gotas", historial)
            self.assertEqual(fase_c, "producto")
            self.assertTrue(any(nombre in respuesta_c for nombre in ("Strestop", "Ansiolife")),
                            respuesta_c)
            self.assertNotIn("No tengo gotas", respuesta_c)
            self.assertEqual(self.llamadas_vendedor[-1]["presentacion"], "gotas")

            respuesta_d, fase_d, historial = producto.responder("como estas?", historial)
            self.assertEqual(fase_d, "producto")
            self.assertNotIn("¡hola", respuesta_d.lower())
            self.assertFalse(respuesta_d.lower().startswith("hola"))
            self.assertIn("estrés", respuesta_d.lower())


if __name__ == "__main__":
    unittest.main()
