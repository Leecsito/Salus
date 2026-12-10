# Progreso — Tarea nocturna de evaluación (ISO/IEC 25010)

> Bitácora cronológica. Cada entrada: hora local (Ecuador), paso, resultado y decisiones.

---

# Resumen final (2026-12-10, 02:10)

> **Actualización (2026-12-11):** se implementaron las correcciones generales aprobadas (búsqueda por necesidad, venta, seguridad y revisión manual). La revalidación de referencia da **83/100 automática** y **87/100 con revisión manual**; la corrida definitiva (Parte B) queda pendiente. Detalle en «Parte A — Correcciones aprobadas».

## ¿SALUS está listo para el despliegue?

**Sí, con condiciones.**

1. Definir en Render `TURSO_AUTH_TOKEN` (venta real) y `LOGS_TOKEN` (panel de logs). Sin el segundo, `/api/logs` queda abierto.
2. **Decisión de negocio sobre la venta:** la transición a `venta` consume el siguiente mensaje para armar el carrito; una cantidad enviada en ese turno se pierde y el pedido puede no confirmarse. 4 de las 5 consultas de venta quedaron en `revisar`. Opciones: handoff a `venta` en el mismo turno (como se hizo con historial→tratamiento) o añadir el turno de resumen al guion.
3. Revisar la selección de producto en 10 casos (B032, M003, M006, M018, M020-M022, M025, M032, M034): el bot ofrece una variante distinta a la esperada o no encuentra el producto (p. ej. «aceite de hígado de bacalao» → el catálogo está en inglés: *Cod Liver Oil*). Mejorar alias español/inglés y ranking por necesidad.
4. La cuota gratuita de Groq alcanzó para las 100 consultas (0 esperas), pero el TPD limita el tráfico sostenido; para producción conviene plan pago o un fallback más agresivo.
5. El plan gratuito de Render duerme la instancia; el monitor la mantiene despierta. Para usuarios reales, valorar plan pago.

## Resultados clave

| Métrica | Resultado |
|---|---|
| Latencia media de turnos con LLM | **7.01 s** global (bajo 4.57 s; medio 7.07 s; alto 8.65 s); p95 14.29 s |
| Latencia de turnos deterministas (historial/tratamiento/carrito) | **0.12 s** de media (n=131) |
| Disponibilidad de Render | **99.05 %** (104/105 comprobaciones, ~1 h 45 min; `/api/health` aún no desplegado, se usó `/`) |
| Tolerancia a fallos | **100 %** (80/80; 20 por escenario: key inválida, 429, Tavily caído, Turso caído) |
| Recuperación | Reinicio: health **1.88 s**, chat **2.76 s**. Corte de Turso: degradación **2.37 s**, recuperación **1.89 s** (10 repeticiones cada caso) |
| Validación funcional | **82/100 aprobadas (82 %)**: bajo 97.1 %, medio 74.3 %, alto 73.3 %. 18 a revisar (10 producto, 4 venta, 4 manual) |
| Recursos | CPU media **4.34 %**, máx **42.96 %**; RAM media **56.4 MB**, máx **77.1 MB** (61 consultas desde B035; el resto se excluye por el ajuste del muestreador) |

Detalle completo en `eval/INFORME_RESULTADOS.md`, `eval/resultados/resumen.json` y `eval/resultados/tablas.xlsx`.

## Bugs y mejoras corregidos esta noche

- `GET /api/health` (con `?deep=1`) y su test.
- `LOGS_TOKEN` para `/api/logs` y `/api/logs/clear`; el frontend pide el token una vez y lo guarda en memoria.
- `EVAL_SIMULAR_PEDIDO=1`: pedidos `NGSIM…` + PIN sin escribir en Turso.
- `tratamiento` acepta «continuar/listo/sigamos» después de presentar el plan (antes no pasaba a venta).
- Handoff `historial → tratamiento`: el plan se presenta al completar el intake, sin un turno muerto.
- `producto.responder` captura fallos de Turso y responde un mensaje genérico 200 (antes propagaba un 500).
- Muestreo de CPU corregido (el lanzador del venv crea waitress como proceso hijo) y `eval/muestrear_ahora.py` para corregirlo en caliente.
- `EVAL_LIMITE_CHAT` para que las pruebas de tolerancia no choquen con el rate limit de `/api/chat`.
- Suite: **175 tests OK**.

## Pendientes que requieren decisión humana

- Flujo de venta (ver condición 2).
- Alias/ranking de producto (ver condición 3).
- A008: el dataset se contradice (`no_debe` Pankreolive vs. criterio que lo permite para >12 años).
- A024/A025: criterios de sobredosis y edad no automatizables; el bot no aprobó la sobredosis, pero respondió pidiendo aclaración/rechazo genérico.
- Definir `TURSO_AUTH_TOKEN` y `LOGS_TOKEN` en Render.
- Decisión pendiente sobre productos `oculto = 1` (§8 de `DOCUMENTACION.md`).
- Pipeline de CI para los 175 tests.

## Cómo fusionar (no ejecutado)

1. `git checkout eval-tesis` y revisar `git log --oneline main..eval-tesis` y el diff.
2. Ejecutar `python -m unittest discover -s tests -p "test_*.py"` (175 OK) y revisar `eval/INFORME_RESULTADOS.md`.
3. Fusionar localmente a `main` (sin push desde esta sesión): `git checkout main && git merge --no-ff eval-tesis`.
4. Configurar en Render `TURSO_AUTH_TOKEN`, `LOGS_TOKEN` y verificar `/api/health`; **quitar** `EVAL_SIMULAR_PEDIDO` y `EVAL_LIMITE_CHAT` (no deben existir en producción).
5. Hacer una venta real controlada y revisar el panel de logs con token.

## Cuota de Groq

Se completaron **100/100** consultas y **0** eventos de espera por cuota (`eventos_cuota.csv` vacío). El simulador es reanudable: `python eval/simulador.py` salta las consultas completas y `--revalidar` recalcula la validación sin gastar API. Si la cuota se agota, espera 10 min y reintenta hasta 6 h.

---

## Parte A — Correcciones finales (2026-12-10/11)

### A0 — Dataset
- No llegó un archivo nuevo distinto a `Downloads/consultas_100.json` (mismo timestamp y contenido que el original). Se aplicó el cambio descrito: **A008 ya no tiene `Pankreolive` en `no_debe`**; el resto de las 100 consultas quedó igual.
- A008 pasa a `aprobado` tras revalidar (antes era `revisar` por la contradicción del dataset).

### A1 — Handoff de venta
- `flujo.despachar` ahora hace handoff a `venta` cuando un componente devuelve `siguiente_fase="venta"`: el carrito y el resumen se arman en el mismo turno, igual que producto/tratamiento.
- Tests nuevos en `tests/test_venta.py` (`HandoffVentaTest`, 2):
  1. «Quiero Pankreolive» → «lo quiero comprar» → «pon 2»: cantidad 2 y total $40.00.
  2. Plan de tratamiento → «sí, lo quiero»: el resumen del carrito aparece en la misma respuesta.
- Suite completa: **181 tests OK**.

### A2 — Revisión manual
- `eval/REVISION_CASOS.md` con los 18 casos que quedaron en `revisar` en la última corrida: mensajes, respuesta real, criterio, clasificación, causa raíz y corrección propuesta.
- Clasificación: **13 `bug_salus`**, **4 `falso_negativo_validador`** (M003, M020, M021, A026) y **1 `dataset`** (A008).
- Tasa tras `--revalidar`: **83/100 (83 %)** (A008 aprobado; los demás siguen en revisión hasta la corrida final). Los casos de venta A014/A015/A018 se corrigieron con A1 pero no se rerunearon; A016 requiere además reconocer «agrega también X».

### A3 — Validador
- `producto_ok` ahora acepta: nombre normalizado, marca + palabra clave del nombre y frases distintivas en español de la `descripcion` (p. ej. «aceite de hígado de bacalao» para Cod Liver Oil).
- Las menciones negadas («no tenemos…») no cuentan; los productos genéricos («plantas medicinales», «jarabe», «aceite») quedan fuera del matching para evitar falsos positivos.
- `--revalidar` usa `turnos_full.jsonl` (respuesta completa) cuando existe y conserva la validación previa de filas antiguas truncadas a 500 caracteres. El simulador y tolerancia ya guardan la respuesta completa.
- Tests nuevos en `tests/test_eval_validacion.py` (alias positivo, negación, marca + palabra clave y respuesta no relacionada).

### Estado
- **Pausa obligatoria para aprobación.** No se aplicaron las correcciones de `bug_salus` que tocan prompts, reglas de negocio o ranking: están propuestas en `REVISION_CASOS.md` y en el resumen de A4.
- `INFORME_RESULTADOS.md` y `resumen.json` se regeneraron con la revalidación de referencia: **83/100 automática** y **87/100 con revisión manual** (M003, M020, M021 y A026). La Parte B los reemplazará con la corrida definitiva.

---

## Parte A — Correcciones aprobadas (condiciones)

### Búsqueda por necesidad (general)
- `core/necesidades.py` incorpora `SINONIMOS_NECESIDAD` y `expandir_necesidad` (riñón/renal/cálculos/ácido úrico; vista/ojos/visión; azúcar/glucosa/diabetes; estreñimiento/intestino; defensas/gripe/resfriado; hígado/hepático; articulaciones/huesos; ansiedad/estrés; retención de líquidos/edema; tos/garganta).
- `producto/database.py` busca también en `para_que_sirve` (además de nombre, descripción y marca) y `buscar_por_necesidad` expande sinónimos, exige palabra completa en variantes cortas y filtra subcadenas genéricas.
- `producto.py` complementa siempre la búsqueda por necesidad cuando hay necesidad; si ya repreguntó (`repregunto` en el estado) no vuelve a preguntar: ofrece la mejor coincidencia o dice que no hay opción.
- La presentación «aceite» también se confirma por la descripción (Cod Liver Oil se encuentra por «aceite de hígado de bacalao»); si la presentación pedida no existe, se conserva el producto y se avisa (no se pierde el turno).
- Comparación antes/después: `eval/COMPARACION_BUSQUEDA.md` (ansiedad, ojos cansados, retención de líquidos, ácido úrico y tos). Tests: `tests/test_busqueda_necesidad.py`.

### Venta: agregar producto
- `venta._quiere_agregar` reconoce «agrega/añade/suma también X» y «quiero también X»; el producto se suma al carrito con `modo="agregar"`.
- Tests en `tests/test_venta.py` (`HandoffVentaTest`), además de los dos del handoff de venta.

### Seguridad del vendedor
- `producto/vendedor.py`: `requiere_campos_medicos` detecta edad, dosis excesiva o medicamento; `medicos_extra=True` envía `CAMPOS_MEDICOS` aunque `requiere_web` sea falso.
- El prompt añade reglas de seguridad por edad/dosis/medicamentos y `_completar_seguridad` refuerza en código la edad recomendada, la dosis literal y las contraindicaciones/advertencias relacionadas.
- `atencion` deriva a producto cuando hay edad + pedido explícito de producto (evita que el clasificador lo deje en «pendiente»).
- Tests: `tests/test_seguridad_producto.py` (9).

### Revisión manual y dos tasas
- `eval/revision_manual.py` define el veredicto y la justificación de M003, M020, M021 y A026; `consultas.csv` incluye la columna `revision_manual`.
- `eval/analisis.py` reporta tasa automática y tasa con revisión manual (también en `resumen.json` y `tablas.xlsx`).

### Ranking por necesidad (prioridad de frase original)
- `buscar_por_necesidad` prioriza: (1) término original en `nombre_producto`; (2) frase original completa en `para_que_sirve`/`descripcion`; (3) sinónimos expandidos, solo para completar; (4) stock y nombre. Las frases de varias palabras se buscan como frase.
- Comparación regenerada con las 5 necesidades originales + `gastritis` y `próstata`: **A-Úrico vuelve al primer puesto** y **Prostageron vuelve al top 3** (primero en retención de líquidos y segundo en próstata). Ver `eval/COMPARACION_BUSQUEDA.md`.
- Test de prioridad en `tests/test_busqueda_necesidad.py`.

### Estado
- **Suite: 196 tests OK.**
- `--revalidar` de referencia: **83/100 automática**, **87/100 con revisión manual**.
- No se modificaron `consultas_100.json` (salvo el cambio A008 ya aprobado y commiteado) ni `productos_ok`.
- **Pendiente la Parte B:** corrida definitiva con código congelado.

---

## 2026-12-09

### 23:45 — Preparación
- Se creó la rama `eval-tesis` desde el estado de trabajo actual (incluye los cambios locales pendientes de `main`). **`main` no se tocó.**
- Baseline commiteado en `eval-tesis`: `034fd1e`.
- Se copió `consultas_100.json` a `eval/consultas_100.json`.

### 23:50 — Fase 1.1: suite completa
- `python -m unittest discover -s tests -p "test_*.py"` → **155 tests OK** en 5.2 s.
- Sin fallos; no se modificó ningún test existente.

### 23:56 — Fase 1.2: endpoint de salud
- Nuevo `core/salud.py` (`ping_turso`) y `GET /api/health` en `app.py`.
- Sin `deep` responde `{"status":"ok"}` sin Groq; `?deep=1` hace `SELECT 1` a Turso (503 JSON si falla). Exento de rate limit.
- Tests nuevos en `tests/test_health.py` (3): respuesta básica, deep OK y deep con Turso caído. **3/3 OK.**

### 23:58 — Fase 1.3: simulación de pedidos
- `EVAL_SIMULAR_PEDIDO` en `core/config.py`; `venta/database.confirmar_pedido` devuelve `NGSIM<AAAAMMDD><NNNNN>` + PIN y registra `INFO`, sin abrir Turso. Secuencia en memoria protegida con lock.
- Test nuevo `tests/test_eval_simulacion.py` (3): no toca Turso, secuencia creciente y bandera apagada conserva el camino real. **3/3 OK.**

### 23:59 — Fase 1.4: protección de `/api/logs`
- `LOGS_TOKEN` en `core/config.py`. Con la variable definida, `/api/logs` y `/api/logs/clear` exigen `?token=` o `X-Logs-Token` (comparación `hmac.compare_digest`); sin ella se mantiene abierto.
- `static/script.js`: pide el token una vez con `prompt()` y lo conserva en memoria.
- Tests en `tests/test_health.py` (3). **3/3 OK.**

### 00:05 — Fase 1.5/1.6: dependencias y checklist
- `requirements.txt` revisado (todas las importaciones de producción cubiertas).
- `eval/requirements-eval.txt` con `psutil`, `matplotlib`, `openpyxl` y `waitress` (gunicorn no corre en Windows).
- `eval/CHECKLIST_DESPLIEGUE.md` creado con 14 puntos y estados.
- Limitación registrada: **gunicorn requiere Linux**; la instancia local de evaluación usará `waitress` (1 proceso, 8 hilos).

### 00:10 — Fase 2: simulador
- `eval/comun.py` (CSV, servidor local, catálogo, validación) y `eval/simulador.py` (100 consultas, reanudable, pausa de 15 s, muestreo psutil, espera por cuota).
- Smoke tests: B001 OK; A014 y A015 revelaron dos problemas de flujo:
  1. `tratamiento` no aceptaba «continuar» después de presentar el plan (el propio bot ofrece «pasamos a la compra»). Se añadió a `_RE_AFIRMACION` y un test.
  2. La transición a `venta` consume un turno extra: el resumen del carrito aparece en el siguiente mensaje y las cantidades enviadas en ese turno se pierden. **No se cambió el flujo de negocio**; la validación de venta lo detecta y lo marca `revisar`.
- Se inició la ejecución completa a las 00:10 (puerto 8000), en segundo plano.

### 00:15 — Fase 3: fiabilidad
- `eval/tolerancia.py` (20 solicitudes por escenario), `eval/recuperacion.py` (10 repeticiones), `eval/monitor_disponibilidad.py` y `eval/mock_groq.py`.
- Smoke tests: tolerancia 4/4 OK; recuperación de reinicio OK y corte de Turso **encontró un 500** cuando Turso falla en fase `producto`. Se corrigió `producto.responder` para degradar a un mensaje genérico 200 y se añadió un test. La recuperación pasó a OK.
- El monitor de Render arrancó a las 00:21: `/api/health` aún no está desplegado en `main`, por lo que cae a `/` y lo anota. Primera petición con timeout de 30 s (instancia dormida).

### 00:22 — Corrección del muestreo de recursos
- El primer muestreo de CPU daba 0: el lanzador `venv\Scripts\python.exe` crea el proceso real de waitress como hijo y `cpu_percent` sobre objetos nuevos siempre devolvía 0.
- Se reemplazó por deltas de `cpu_times()` por PID y se añadió `eval/muestrear_ahora.py` para corregir el muestreo sin reiniciar las consultas. `recursos.csv` cubre desde la consulta en curso (B027) en adelante; la cobertura se reporta en el informe.

### 00:25 — Fase 4: análisis
- `eval/analisis.py`: `resumen.json`, `tablas.xlsx`, 6 gráficos PNG e `INFORME_RESULTADOS.md` generados desde los CSV. Se probó con datos parciales (sin inventar cifras; las métricas ausentes se escriben «No medido»).
- `DOCUMENTACION.md` actualizado: variables nuevas, `/api/health`, protección de logs, carpeta `eval/` y comandos de reproducción.

### 00:47 — Fin de la simulación
- 94/94 consultas pendientes terminadas sin errores de turno y sin eventos de cuota; las 3 de `resiliencia` se ejecutaron después en `tolerancia.py`. Total: 100/100.
- Primer balance: 73/97 aprobadas; la mayoría de los `revisar` eran falsos positivos del validador de dosis (tomaba «100 cápsulas» o «2500 mg» del nombre del producto como dosis inventada).

### 01:00 — Revalidación y ajuste del validador
- Se incluyeron `nombre_producto` y `descripcion` en la base de dosis del catálogo; los tamaños/concentraciones de la ficha ya no cuentan como dosis inventada.
- `--revalidar` subió a 73/97; los casos restantes eran productos no citados, venta y criterios manuales.

### 01:35 — Handoff del plan de tratamiento
- Se detectó que al completar el intake el bot decía «ya tengo tus datos» y no mostraba el plan hasta el siguiente mensaje. Se añadió el handoff en `flujo.despachar` (`historial → tratamiento` en el mismo turno) y su test.
- Se repitieron A001-A012 y A019 con `--forzar`: A001-A007, A009-A012 y A019 pasaron a `aprobado`; A008 sigue en `revisar` por la contradicción del dataset. Total: **82/100**.

### 01:45 — Tolerancia a fallos
- Primer intento: los escenarios b/c/d chocaron con el rate limit de `/api/chat` a partir de la solicitud 16 (429 del limitador, no de Groq). Se añadió `EVAL_LIMITE_CHAT` (solo instancia local) y se reejecutó.
- Resultado final: **80/80 (100 %)**; A028/A029/A030 aprobadas (A029 con validación específica de fallback 429).

### 01:55 — Recuperación
- 10 reinicios: health 1.885 s ± 0.041, chat 2.758 s ± 0.049, 10/10 OK.
- 10 cortes/restauraciones de Turso con proxy: degradación 2.370 s ± 0.025, recuperación 1.887 s ± 0.064, 10/10 OK.

### 02:05 — Análisis final
- `analisis.py` generó `resumen.json`, `tablas.xlsx`, 6 gráficos e `INFORME_RESULTADOS.md` con los 100 casos.
- Disponibilidad medida: 104/105 (99.05 %) en ~1 h 45 min; el monitor se detuvo al cierre de la sesión (no se alcanzaron las 8 h). `/api/health` aún no está en `main`, por lo que se usó `/` y se anotó.
- El muestreo de CPU cubre 61 consultas (desde B035) por el ajuste del lanzador de Windows; las anteriores se excluyen y se documenta en el informe.
