"""Test de latencia: los términos de busqueda se consultan en paralelo (punto 6)."""
import asyncio
import time
import unittest
from unittest.mock import AsyncMock, patch

from producto import producto


class LatenciaTest(unittest.TestCase):
    def setUp(self):
        self._kb = patch.object(producto.comp_kb, "KB_BUSQUEDA", False)
        self._kb.start()
        self.addCleanup(self._kb.stop)

    def test_terminos_en_paralelo(self):
        llamadas = []

        async def fake_buscar(termino, necesidad="", presentacion=""):
            llamadas.append(termino)
            await asyncio.sleep(0.15)
            return [{
                "nombre": f"Producto {termino}", "marca": "Marca",
                "descripcion": "estrés", "para_que_sirve": "estrés",
                "precio": "$1.00", "enlace": None, "disponible": True,
            }]

        datos = {
            "termino": "", "necesidad": "estrés", "intencion": "producto",
            "requiere_web": False,
            "busqueda": ["valeriana", "pasiflora", "relajante", "nervios y sustos"],
            "fallo": False, "limite_diario": False,
        }

        def fake_vendedor(*args, **kwargs):
            return "respuesta"

        with patch.object(producto, "extraer_termino", return_value=datos), \
             patch.object(producto, "buscar_producto", fake_buscar), \
             patch.object(producto, "buscar_por_necesidad", new=AsyncMock(return_value=[])), \
             patch.object(producto, "generar_respuesta_vendedor", fake_vendedor):
            inicio = time.perf_counter()
            asyncio.run(producto.ejecutar_busqueda_producto(
                "algo para el estres", "", {}))
            transcurrido = time.perf_counter() - inicio

        self.assertEqual(len(llamadas), 4)
        # Secuencial serían 0.60 s; en paralelo debe rondar 0.15 s.
        self.assertLess(transcurrido, 0.50)


if __name__ == "__main__":
    unittest.main()
