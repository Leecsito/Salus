# Bloqueos y decisiones — tarea nocturna 2026-12-10/11

## 1. Falta `eval/PROMPT_CORRECCIONES_Y_CORRIDA_FINAL.md`

El archivo no existe en el repositorio, en `Downloads` ni en el historial de
git. Para no detener la tarea se usa la metodología equivalente ya disponible:

- `eval/README.md` (ejecución, CSV, validación, disponibilidad, tolerancia y recuperación).
- `Downloads/PROMPT_NOCHE_SALUS.md` (definición original de las fases).
- `eval/PROGRESO.md` (corrida preliminar y métricas de referencia).

La Parte B se ejecuta con el mismo simulador (`eval/simulador.py`) y los mismos
scripts de fiabilidad (`eval/monitor_disponibilidad.py`, `eval/tolerancia.py`,
`eval/recuperacion.py`), sobre el código congelado y contra la instancia
desplegada cuando la configuración de Render lo permita.

## 2. Acceso a Render

No hay sesión iniciada en el panel de Render en el navegador y no hay token de
API de Render en el entorno. Por tanto **no se pueden leer ni cambiar** las
variables de entorno del servicio desde esta sesión:

- `MODO_PRUEBA`
- `KB_BUSQUEDA`
- `EVAL_SIMULAR_PEDIDO`
- `EVAL_LIMITE_CHAT`

`GET /api/health` solo devuelve `{"status":"ok"}` (o `turso` con `?deep=1`); no
expone esas banderas. Se confirma el estado del servicio, pero no la
configuración interna.

**Consecuencia de seguridad:** no se ejecutarán consultas de venta contra
Render hasta confirmar que `EVAL_SIMULAR_PEDIDO=1`. Si no se puede confirmar, la
Parte B se limitará a las consultas que no confirman pedidos y se documentará la
cobertura parcial; nunca se arriesga un pedido real.

## 3. Ollama

El servicio local no estaba corriendo al iniciar la noche. Se levantó con
`ollama serve` (`127.0.0.1:11434`) y el modelo `qwen2.5:7b` ya estaba
descargado. Esto no afecta la Parte B (Groq), solo la verificación local.

## 4. CPU/RAM en Render

El muestreador de `psutil` mide el proceso local; Render no expone CPU/RAM por
un endpoint público. En la Parte B contra Render, CPU/RAM se reportará como
**no medido en Render** y se conservarán las métricas locales de la corrida
preliminar como referencia, sin presentarlas como métricas del hosting.
