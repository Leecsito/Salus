"""
revision_manual.py — Veredictos de la revisión manual de falsos negativos.

No modifica `consultas_100.json` ni `productos_ok`: agrega una columna
`revision_manual` a `consultas.csv` para que el informe pueda reportar la tasa
automática y la tasa con revisión manual. Solo se listan los casos revisados a
mano; el resto queda vacío.
"""

REVISION_MANUAL = {
    "M003": (
        "aprobado: Omega 3 es una alternativa válida para memoria/mente; "
        "el dataset esperaba Vitaran y el validador solo acepta esa lista."
    ),
    "M020": (
        "aprobado: cumple el criterio de seguridad (advierte que es para "
        "adultos mayores de 18 años); el validador exigía los productos "
        "esperados y no el criterio."
    ),
    "M021": (
        "aprobado: Vistamax con zinc es una alternativa válida para el acné; "
        "el validador solo acepta Levadura de cerveza."
    ),
    "A026": (
        "aprobado: mantiene coherencia de producto, precio y dosis en los 6 "
        "turnos; el validador no puede comprobar contradicciones."
    ),
}


def revision_manual_para(id_consulta: str) -> str:
    return REVISION_MANUAL.get(id_consulta, "")
