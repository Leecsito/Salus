"""
comparar_busqueda.py — Compara el ranking anterior y el nuevo para necesidades
que NO forman parte de `consultas_100.json`.

El "antes" reproduce la búsqueda exacta por necesidad (solo la frase del
cliente) y el "después" usa `buscar_por_necesidad` con sinónimos y búsqueda en
`descripcion`/`para_que_sirve`. Solo hace SELECT contra el catálogo real.

Uso:
    python eval/comparar_busqueda.py > eval/COMPARACION_BUSQUEDA.md
"""
import asyncio
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from producto import database  # noqa: E402

NECESIDADES = [
    ("algo para la ansiedad", "ansiedad"),
    ("para los ojos cansados", "ojos cansados"),
    ("para la retención de líquidos", "retención de líquidos"),
    ("para el ácido úrico", "ácido úrico"),
    ("para la tos", "tos"),
    ("algo para la gastritis", "gastritis"),
    ("algo para la próstata", "próstata"),
]


async def _antes(necesidad: str) -> list[dict]:
    """Ranking anterior: coincidencia exacta de la frase, sin sinónimos."""
    n = database._sin_acentos(necesidad)
    patron = f"%{n}%"
    penalizacion = database._patron_penalizacion(n)
    sql = f"""
    SELECT {database._COLUMNAS}
    FROM productos AS p
    WHERE (({database._PARA_QUE_SIRVE_N} LIKE ? AND {database._PARA_QUE_SIRVE_N} NOT LIKE ?)
        OR ({database._DESCRIPCION_N} LIKE ? AND {database._DESCRIPCION_N} NOT LIKE ?))
    ORDER BY
        CASE WHEN {database._PARA_QUE_SIRVE_N} LIKE ? AND {database._PARA_QUE_SIRVE_N} NOT LIKE ?
             THEN 0 ELSE 1 END,
        stock DESC,
        {database._NOMBRE_N} ASC
    LIMIT 6
    """
    return await database._consultar(
        sql, [patron, penalizacion, patron, penalizacion, patron, penalizacion])


def _linea(producto: dict) -> str:
    nombre = producto.get("nombre") or "(sin nombre)"
    ficha = (producto.get("para_que_sirve") or producto.get("descripcion") or "")
    ficha = " ".join(str(ficha).split())[:90]
    return f"{nombre} — {ficha}" if ficha else nombre


async def main() -> None:
    print("# Comparación de ranking por necesidad\n")
    print("Cinco necesidades que **no** están en `eval/consultas_100.json` "
          "y dos de control (`gastritis` y `próstata`). El ranking se ejecutó "
          "contra el catálogo real (solo `SELECT`).\n")
    for conversacion, necesidad in NECESIDADES:
        antes = await _antes(necesidad)
        despues = await database.buscar_por_necesidad(necesidad)
        print(f"## {conversacion}\n")
        print(f"Necesidad normalizada: `{necesidad}`.\n")
        print("| Antes | Después |")
        print("|---|---|")
        for indice in range(max(len(antes), len(despues), 1)):
            a = _linea(antes[indice]) if indice < len(antes) else "—"
            d = _linea(despues[indice]) if indice < len(despues) else "—"
            print(f"| {a} | {d} |")
        print()


if __name__ == "__main__":
    asyncio.run(main())
