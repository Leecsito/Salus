# Evaluación de tesis — Fase 6 (ISO/IEC 25010)

Esta carpeta contiene el arnés de evaluación de **Eficiencia de Desempeño y
Fiabilidad** de SALUS: 100 consultas simuladas (35 de nivel bajo, 35 medio y 30
alto), pruebas de disponibilidad, tolerancia a fallos y recuperación, y el
análisis que genera las tablas, gráficos e informe.

## Requisitos

```powershell
pip install -r requirements.txt -r eval/requirements-eval.txt
```

`gunicorn` no arranca en Windows (requiere `fcntl`). La instancia local usa
**waitress** con 1 proceso y 8 hilos, la misma concurrencia del `Procfile`; en
Render se sigue usando gunicorn. El simulador inyecta `MODO_PRUEBA=1` y
`EVAL_SIMULAR_PEDIDO=1` en el proceso hijo: **no escribas esos valores en el
`.env` de producción**.

Variables necesarias en `.env`: `GROQ_API_KEYS`, `TURSO_URL`, `TURSO_TOKEN` y
`SECRET_KEY`. Opcionales: `TAVILY_API_KEY` y `LOGS_TOKEN`.

## Ejecución

```powershell
# 1. 100 consultas (reanudable; espera EVAL_PAUSA_S=15 s entre turnos con LLM)
python eval/simulador.py

# 2. Disponibilidad de Render (otra terminal; 8 h máximo)
python eval/monitor_disponibilidad.py --horas 8

# 3. Tolerancia a fallos (después de las consultas; 20 solicitudes por escenario)
python eval/tolerancia.py

# 4. Recuperación (10 repeticiones por caso)
python eval/recuperacion.py

# 5. Análisis, Excel, gráficos e informe
python eval/analisis.py
```

Opciones útiles del simulador:

```powershell
python eval/simulador.py --solo B001,M001        # solo algunas consultas
python eval/simulador.py --forzar --solo A014    # repetir aunque estén completas
python eval/simulador.py --sin-pausa --limite 3  # desarrollo rápido
python eval/simulador.py --revalidar             # recalcular consultas.csv sin API
```

## Salidas (`eval/resultados/`)

| Archivo | Contenido |
|---------|-----------|
| `turnos.csv` | Una fila por turno: latencia, HTTP, fase, respuesta recortada, error. |
| `turnos_full.jsonl` | Respuesta completa por turno (sin el recorte de 500) para `--revalidar`. |
| `consultas.csv` | Validación funcional por consulta (`aprobado`/`revisar`) y columna `revision_manual` con veredicto y justificación. |
| `recursos.csv` | CPU, RSS y memoria del proceso cada 1 s. |
| `disponibilidad.csv` | Monitor de Render: status y latencia cada 60 s. |
| `tolerancia.csv` y `tolerancia_resumen.csv` | Fallos controlados por escenario. |
| `recuperacion.csv` | Reinicio del servidor y corte/restauración de Turso. |
| `resumen.json`, `tablas.xlsx`, `graficos/*.png` | Resultados agregados. |
| `eventos_cuota.csv` | Esperas por cuota agotada de Groq. |

El informe final se escribe en `eval/INFORME_RESULTADOS.md` y la bitácora de la
noche en `eval/PROGRESO.md`. La comparación antes/después del ranking por
necesidad está en `eval/COMPARACION_BUSQUEDA.md`.

## Notas metodológicas

- **Una cookie nueva por consulta.** Antes de los turnos se envía `"Hola"`
  (fase saludo) y no se contabiliza.
- **Pausa entre turnos con LLM** (`EVAL_PAUSA_S`, 15 s) para no agotar el TPD de
  Groq. Los turnos deterministas (historial, tratamiento y carrito) no esperan.
- **Límite de `/api/chat`:** la instancia local de evaluación sube el límite a
  1000/min y 10000/día con `EVAL_LIMITE_CHAT`, para que el 429 del limitador no
  se confunda con el 429 de Groq. Producción mantiene 30/min y 500/día.
- **Cuota:** si aparece `MENSAJE_SIN_CUOTA` o un 429 por TPD, el simulador
  registra el evento, espera 10 min y reintenta hasta 6 h. Es reanudable: al
  reiniciar descarta las consultas incompletas y salta las completas.
- **Fallos controlados:** la rotación de keys usa Groq real; 429, Tavily caído,
  Turso caído y recuperación usan un mock local de Groq (`GROQ_BASE_URL`) para
  aislar la dependencia y no gastar cuota. La rotación se verifica en el log.
- **Handoff de venta:** al entrar desde `producto` o `tratamiento`, el carrito
  y el resumen se arman en el mismo turno; el siguiente mensaje («pon 2»,
  «continuar») se interpreta sobre el carrito. El flujo está cubierto por tests.
- **Validación funcional:** `producto_ok` acepta el nombre, la marca + palabra
  clave y alias en español de la `descripcion` (p. ej. «hígado de bacalao» para
  Cod Liver Oil), normalizados sin tildes. Una mención negada no cuenta.
- **Revisión manual:** `consultas.csv` incluye `revision_manual` con el veredicto
  y la justificación de los falsos negativos; `eval/analisis.py` reporta la tasa
  automática y la manual. El detalle está en `eval/REVISION_CASOS.md`.
- **Búsqueda por necesidad:** `core/necesidades.py` expande sinónimos y
  `buscar_por_necesidad` prioriza la frase original (nombre > ficha > sinónimos >
  stock/nombre); las frases de varias palabras se buscan como frase. La
  comparación está en `eval/COMPARACION_BUSQUEDA.md`.
- **`--revalidar`:** recalcula `consultas.csv` sin llamar a SALUS; usa
  `turnos_full.jsonl` cuando existe y conserva la validación previa de filas
  antiguas truncadas a 500 caracteres.
- **Turso:** la evaluación solo hace `SELECT`. La confirmación de pedidos usa
  `EVAL_SIMULAR_PEDIDO=1` y devuelve IDs `NGSIM...` sin escribir en la base.
- **Privacidad:** los datos clínicos y del comprador viven en la cookie de
  sesión; los CSV recortan las respuestas a 500 caracteres (la copia completa
  queda en `turnos_full.jsonl`).
