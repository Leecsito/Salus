# Checklist de despliegue — SALUS

**Fecha:** 2026-12-09 · **Rama:** `eval-tesis` · **Commit de referencia:** fase 1

| # | Punto | Estado | Evidencia / observación |
|---|-------|--------|--------------------------|
| 1 | Tests en verde | ✅ | `python -m unittest discover -s tests -p "test_*.py"`: 196 tests OK (155 de línea base + 41 nuevos de salud, token de logs, simulación, validación del arnés, búsqueda por necesidad, seguridad del vendedor, venta y degradación de producto). |
| 2 | Variables obligatorias | ✅ | `core/config.validar_config()` se ejecuta al importar `app.py` y aborta con detalle si falta `GROQ_API_KEYS`, `TURSO_URL`, `TURSO_TOKEN` o `SECRET_KEY`. |
| 3 | `SECRET_KEY` presente | ✅ | Obligatoria, sin valor por defecto; `app.secret_key = SECRET_KEY`. En `.env` local está definida; en Render debe existir (no se sube al repo). |
| 4 | Cookies seguras | ✅ | `SESSION_COOKIE_HTTPONLY=True`, `SESSION_COOKIE_SAMESITE="Lax"` y `SESSION_COOKIE_SECURE` activado cuando existe `RENDER`. |
| 5 | Rate limiting activo | ✅ | Flask-Limiter: `/api/chat` 30/min y 500/día por IP; `/api/logs` 60/min; `/api/logs/clear` 10/min. `/api/health` exento (monitores). La instancia local de evaluación sube el límite con `EVAL_LIMITE_CHAT` para que el 429 del limitador no se confunda con el 429 de Groq; producción conserva el valor por defecto. |
| 6 | Logs protegidos | ✅ | Si `LOGS_TOKEN` está definido, `/api/logs` y `/api/logs/clear` exigen `?token=` o `X-Logs-Token` (comparación en tiempo constante). Sin la variable se mantiene el comportamiento abierto de desarrollo. El panel del frontend pide el token una vez y lo guarda en memoria. **Acción de despliegue:** definir `LOGS_TOKEN` en Render. |
| 7 | Errores siempre en JSON | ✅ | Handlers globales para 404, 429, 500 y `Exception`; `/api/chat` captura cualquier fallo y responde JSON genérico. `/api/health?deep=1` devuelve 503 JSON si Turso falla. |
| 8 | `MODO_PRUEBA` documentado | ✅ | `DOCUMENTACION.md` §7.B; `validar_config()` exige las listas de productos y enfermedades cuando está activo. Configuración actual: 60 productos y enfermedades 8 y 77. |
| 9 | Token de escritura | ⚠️ | `TURSO_TOKEN_ESCRITURA` cae a `TURSO_AUTH_TOKEN` o a `TURSO_TOKEN`. En local hay `TURSO_AUTH_TOKEN`; **falta confirmar que esté definido en Render** antes de abrir la venta real. La simulación de evaluación no escribe. |
| 10 | Endpoint de salud | ✅ | `GET /api/health` → `{"status":"ok"}` sin llamar a Groq; `?deep=1` hace `SELECT 1` a Turso (200/503). Test en `tests/test_health.py`. |
| 11 | Rotación de keys de Groq | ✅ | `core/groq_cliente.py` rota ante 401/429 y detecta TPD (`es_limite_diario`); `max_retries=0`. |
| 12 | Fallback sin LLM | ✅ | Producto: `_respuesta_sin_llm` con datos reales de Turso y `MENSAJE_SIN_CUOTA` sin estado. Saludo/atención/asesoría: mensaje genérico sin propagar el 500. Tratamiento es determinista. |
| 13 | Servidor de producción | ✅ | `Procfile`: `gunicorn app:app --workers 1 --threads 8 --timeout 120`. |
| 14 | Dependencias de producción | ✅ | `requirements.txt` incluye Flask, Flask-Limiter, gunicorn, groq, httpx, libsql-client, python-dotenv y ddgs (usado por `enrich_products.py`). Las de evaluación van aparte en `eval/requirements-eval.txt`. |
| 15 | Simulación de pedidos | ✅ | `EVAL_SIMULAR_PEDIDO=1` devuelve `NGSIM<AAAAMMDD><NNNNN>` + PIN sin escribir en Turso; apagado por defecto. Tests en `tests/test_eval_simulacion.py` (3). |
| 16 | Handoff del plan de tratamiento | ✅ | Al completar el intake, `flujo.py` presenta el plan en el mismo turno (antes hacía falta un mensaje extra). Test en `tests/test_historial.py`. |
| 17 | Handoff y agregado en venta | ✅ | Al entrar a `venta` el carrito se arma en el mismo turno; «agrega/añade/suma también X» y «quiero también X» se reconocen. Tests en `tests/test_venta.py`. |
| 18 | Seguridad del vendedor | ✅ | Edad, dosis excesiva y medicamentos activan `medicos_extra`, reglas de prompt y `_completar_seguridad`; `atencion` deriva edad + producto. Tests en `tests/test_seguridad_producto.py`. |
| 19 | Búsqueda por necesidad general | ✅ | Sinónimos en `core/necesidades.py`, búsqueda en `descripcion`/`para_que_sirve`, repregunta única y presentación «aceite» por descripción. Tests en `tests/test_busqueda_necesidad.py`. |
| 20 | Revisión manual y dos tasas | ✅ | `consultas.csv` incluye `revision_manual`; el informe reporta tasa automática y manual. Veredictos en `eval/revision_manual.py`. |

## Limitaciones conocidas del entorno

- **Gunicorn no arranca en Windows** (importa `fcntl`). La evaluación local usa `waitress` con 1 proceso y 8 hilos, equivalente funcional al `Procfile`; Render (Linux) sigue usando gunicorn.
- El plan gratuito de Render **duerme** la instancia; la primera petición tras inactividad tarda varios segundos y el monitor de disponibilidad la mantiene despierta.
- La cuota gratuita de Groq (TPD por organización) limita cuántas consultas se pueden ejecutar por día; el simulador es reanudable.
