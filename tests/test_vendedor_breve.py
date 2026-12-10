"""Tests del vendedor tras retirar el validador de formato y la regeneración."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from producto import vendedor


def _p(nombre, precio, slug, como_tomar="", descripcion="estrés"):
    return {
        "nombre": nombre, "marca": "Marca", "descripcion": descripcion,
        "para_que_sirve": "estrés", "precio": precio,
        "enlace": f"https://www.naturesgreenec.com/producto/{slug}",
        "disponible": True,
        "como_tomar": como_tomar, "dosis": como_tomar,
        "contraindicaciones": "No usar en embarazo.",
    }


def _respuesta(texto):
    return SimpleNamespace(choices=[SimpleNamespace(
        message=SimpleNamespace(content=texto))])


class VendedorSinRechazoTest(unittest.TestCase):
    def test_respuesta_larga_se_conserva_sin_regenerar(self):
        producto = _p(
            "Ashwagandha 60 Cápsulas", "$15.00",
            "ashwagandha-60-capsulas-quantumpharm",
            como_tomar="Tomar 2 cápsulas al día con agua.",
            descripcion="Promueve la relajación y el descanso.")
        larga = (
            "Porque el Ashwagandha 60 Cápsulas es una opción natural para el estrés. "
            "Muchas personas lo eligen por su perfil suave. "
            "Puedes verlo aquí https://www.naturesgreenec.com/producto/"
            "ashwagandha-60-capsulas-quantumpharm."
        )
        with patch.object(vendedor, "llamar_groq",
                          return_value=_respuesta(larga)) as mock:
            texto = vendedor.generar_respuesta_vendedor(
                "ashwagandha para el estres? porque?", "Ashwagandha 60 Cápsulas",
                "estrés", [producto], "", [], requiere_web=False)

        self.assertEqual(mock.call_count, 1)
        self.assertIn("Porque", texto)
        self.assertIn("Ashwagandha 60 Cápsulas", texto)

    def test_dato_medico_literal_se_completa_sin_reemplazar(self):
        producto = _p(
            "Ashwagandha 60 Cápsulas", "$15.00",
            "ashwagandha-60-capsulas-quantumpharm",
            como_tomar="Tomar 2 cápsulas al día con agua, preferiblemente con una comida.",
            descripcion="Promueve la relajación.")
        respuesta_llm = "La presentación es en gotas y se toma 2 cápsulas al día con agua."
        with patch.object(vendedor, "llamar_groq",
                          return_value=_respuesta(respuesta_llm)) as mock:
            texto = vendedor.generar_respuesta_vendedor(
                "en gotas, como se toma?", "Ashwagandha 60 Cápsulas", "estrés",
                [producto], "", [], requiere_web=True,
                presentacion="gotas", presentacion_no_disponible=True)

        self.assertEqual(mock.call_count, 1)
        self.assertIn("No tengo gotas para eso con existencias", texto)
        self.assertIn("preferiblemente con una comida", texto)

    def test_busqueda_no_regenera_para_listar_varios(self):
        p1 = _p("Ashwagandha 550 mg 100 Cápsulas", "$50.00",
                "ashwagandha-550-mg-100-capsulas-xtralife")
        p2 = _p("Ashwagandha 600 mg 100 Cápsulas", "$20.00",
                "ashwagandha-600-mg-100-capsulas")
        larga = (
            "Opciones:\n"
            f"- {p1['nombre']}: {p1['precio']} {p1['enlace']}\n"
            f"- {p2['nombre']}: {p2['precio']} {p2['enlace']}"
        )
        with patch.object(vendedor, "llamar_groq",
                          return_value=_respuesta(larga)) as mock:
            texto = vendedor.generar_respuesta_vendedor(
                "algo para el estres", "Ashwagandha", "estrés",
                [p1, p2], "", [], requiere_web=False)

        self.assertEqual(mock.call_count, 1)
        self.assertIn(p1["nombre"], texto)
        self.assertIn(p2["nombre"], texto)


if __name__ == "__main__":
    unittest.main()
