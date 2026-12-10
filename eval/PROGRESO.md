# Progreso — Tarea nocturna de evaluación (ISO/IEC 25010)

> Bitácora cronológica. Cada entrada: hora local (Ecuador), paso, resultado y decisiones.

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
