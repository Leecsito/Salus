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
